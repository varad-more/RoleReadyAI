"""
WebSocket handler for real-time interview streaming.

The handler is intentionally thin: it normalises inbound events, hands them
to the per-session CoachingLoop, and forwards outbound frames produced by
the InterviewerOutputChannel. All "what should the interviewer say next?"
logic lives in app/coaching/.

Client → Server events:
  transcript_chunk   — partial transcript while user speaks
  speech_started     — user started speaking (signals barge-in for voice)
  speech_ended       — user stopped speaking (includes final transcript)
  audio_chunk        — raw audio bytes (base64) for STT
  code_update        — code editor update (coding sessions)
  request_nudge      — explicit candidate hint request
  mode_update        — switch learning/professional mid-session
  end_session        — client requests session end

Server → Client events:
  interviewer_intent      — pre-stream announcement (kind, action, source)
  interviewer_text_delta  — streaming text token (carries kind + action)
  interviewer_audio_chunk — streaming TTS audio
  interviewer_audio_complete — TTS stream done
  phase_update            — phase transition notification
  code_review             — structured live review of latest code update
  latency_metrics         — turn timing metrics
  report_ready            — report generation complete
  error                   — error notification
"""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import WebSocket, WebSocketDisconnect

from app.agents.question_generator import generate_candidate_questions
from app.coaching import (
    CandidateEvent,
    CoachingLoop,
    EventKind,
    InterviewerOutputChannel,
    Urgency,
)
from app.core.context_loader import load_context
from app.core.orchestrator import end_session
from app.features.live_code_review import record_code_update, review_code
from app.models.session import SessionMode, get_session

logger = logging.getLogger(__name__)


async def handle_websocket(websocket: WebSocket, session_id: str) -> None:
    """Main WebSocket handler for a session."""
    await websocket.accept()
    logger.info("WebSocket connected: session=%s", session_id)

    session = get_session(session_id)
    if not session:
        await _send(websocket, {
            "type": "error",
            "code": "SESSION_NOT_FOUND",
            "message": f"Session {session_id} not found",
        })
        await websocket.close()
        return

    ctx = load_context(
        context_file_text=session.context_file_text,
        resume=session.resume,
        job_description=session.job_description,
        company=session.company,
        role_type=session.role_type,
    )

    await _send_phase_update(websocket, session)

    send_lock = asyncio.Lock()

    async def safe_send(payload: dict) -> None:
        async with send_lock:
            await _send(websocket, payload)

    speaker = InterviewerOutputChannel(send=safe_send, session=session, ctx=ctx)
    loop = CoachingLoop(session=session, ctx=ctx, speaker=speaker)
    loop.start()

    # Both of these stay outside the CoachingLoop because they're async
    # *helpers* the loop reads from (latest review, latest candidate questions),
    # not behaviours the loop authors. Keeping them here means we can cancel
    # and restart them per inbound event without blocking the loop's queue.
    #
    # review_task: the in-flight code review. Newer code_update events cancel
    # older reviews so a fast typist doesn't pile up N concurrent LLM calls.
    # question_task: candidate-question generation off transcript_chunks. Same
    # coalescing rule — without it, N partial transcripts produce N LLM calls
    # that trample each other's writes to session.candidate_questions.
    review_task: asyncio.Task | None = None
    question_task: asyncio.Task | None = None

    try:
        while True:
            raw = await websocket.receive_text()
            event = json.loads(raw)
            event_type = event.get("type", "")

            if event_type == "speech_started":
                # Voice barge-in hook: cancel any in-flight TTS the moment
                # the candidate starts talking. For text mode this is a no-op
                # because there's nothing playing.
                speaker.cancel_current()
                session.live_transcript_buffer = ""

            elif event_type == "transcript_chunk":
                chunk = event.get("text", "")
                session.live_transcript_buffer += " " + chunk
                if question_task and not question_task.done():
                    question_task.cancel()
                question_task = asyncio.create_task(
                    generate_candidate_questions(session, ctx, session.live_transcript_buffer)
                )

            elif event_type == "audio_chunk":
                # Voice path placeholder — STT lives in stt_service. The
                # transcribed text feeds the same UTTERANCE event as text
                # input, so the loop doesn't care which modality it came from.
                # (Disabled in text-only prototype to avoid spurious STT calls.)
                pass

            elif event_type == "speech_ended":
                final_transcript = (event.get("final_transcript") or "").strip()
                if not final_transcript:
                    final_transcript = session.live_transcript_buffer.strip()
                session.live_transcript_buffer = ""
                await loop.submit(CandidateEvent(
                    kind=EventKind.UTTERANCE,
                    payload={"transcript": final_transcript},
                ))

            elif event_type == "code_update":
                code = event.get("code", "")
                language = event.get("language", "python")
                logger.debug("Code update: session=%s lang=%s len=%d", session_id, language, len(code))

                record_code_update(session, code, language)
                await loop.submit(CandidateEvent(
                    kind=EventKind.CODE_CHANGE,
                    payload={"language": language},
                ))

                # Cancel any in-flight review so we don't pile up LLM calls
                # while the candidate keeps typing.
                if review_task and not review_task.done():
                    review_task.cancel()

                review_task = asyncio.create_task(
                    _run_code_review(safe_send, loop, session, ctx, code, language)
                )

            elif event_type == "request_nudge":
                reason = event.get("reason", "user_request")
                if reason not in {"user_request", "idle", "review_flag", "drift"}:
                    reason = "user_request"
                await loop.submit(CandidateEvent(
                    kind=EventKind.HINT_REQUEST,
                    payload={"reason": reason},
                ))

            elif event_type == "mode_update":
                new_mode = event.get("mode", "")
                if new_mode in ("learning", "professional"):
                    session.mode = SessionMode(new_mode)
                    logger.info("Mode updated: session=%s mode=%s", session_id, new_mode)

            elif event_type == "end_session":
                if review_task and not review_task.done():
                    review_task.cancel()
                await loop.submit(CandidateEvent(kind=EventKind.SESSION_END))
                report = await end_session(session_id)
                await safe_send({
                    "type": "report_ready",
                    "session_id": session_id,
                    "report": report.model_dump(),
                })
                break

            else:
                logger.warning("Unknown event type: %s", event_type)

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected: session=%s", session_id)
    except Exception as exc:
        logger.error("WebSocket error: session=%s error=%s", session_id, exc, exc_info=True)
        try:
            await _send(websocket, {
                "type": "error",
                "code": "INTERNAL_ERROR",
                "message": str(exc),
            })
        except Exception:
            pass
    finally:
        for t in (review_task, question_task):
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass
        await loop.stop()


async def _run_code_review(
    safe_send,
    loop: CoachingLoop,
    session,
    ctx,
    code: str,
    language: str,
) -> None:
    """
    Run the LLM code review off the inbound event loop. Result is dropped
    silently if cancelled by a newer update or by disconnect.
    """
    try:
        review = await review_code(session, ctx, code, language)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.error("Code review failed: %s", exc, exc_info=True)
        return

    session.latest_code_review = review

    severities = [issue.get("severity") for issue in review.get("issues", [])]
    suggest_nudge = "error" in severities or review.get("status") == "needs_attention"

    try:
        await safe_send({
            "type": "code_review",
            "language": language,
            "review": review,
            "suggest_nudge": suggest_nudge,
            "nudge_reason": "review_flag" if suggest_nudge else None,
        })
    except Exception as exc:
        logger.warning("code_review send failed: %s", exc)

    # Tell the coaching loop a review just landed. The loop currently does
    # not auto-speak on review — beats and the UI banner handle escalation —
    # but having the event in the stream lets future triggers react to it.
    await loop.submit(CandidateEvent(
        kind=EventKind.REVIEW_DONE,
        payload={"suggest_nudge": suggest_nudge},
    ))


async def _send(websocket: WebSocket, data: dict) -> None:
    """Send a JSON event to the client."""
    try:
        await websocket.send_text(json.dumps(data))
    except Exception as exc:
        logger.warning("Failed to send WebSocket message: %s", exc)


async def _send_phase_update(websocket: WebSocket, session) -> None:
    if not session.session_plan:
        return
    current = session.current_phase
    if not current:
        return
    await _send(websocket, {
        "type": "phase_update",
        "phase": current.name,
        "description": current.description,
        "phase_index": session.current_phase_index,
        "total_phases": len(session.session_plan.phases),
    })
