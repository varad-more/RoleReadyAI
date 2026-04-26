"""
InterviewerOutputChannel — single chokepoint for everything the interviewer
"says" to the candidate.

Why a chokepoint:
  - Two triggers can fire at once (a beat + a candidate utterance landing
    in the same tick). Without a serialiser the candidate would see deltas
    interleave.
  - Voice mode needs barge-in: when the candidate starts speaking, an
    INTERRUPT-urgency action must cancel the in-flight stream. A single
    consumer task makes that one line of code instead of a refactor.

Public surface:
  - start() / stop()
  - enqueue(action)
  - cancel_current()  — used by voice barge-in later

The channel does not decide *what* to say. That's the loop + triggers.
"""
from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import Awaitable, Callable

from app.coaching.actions import ActionKind, CoachingAction, Urgency
from app.coaching.generators import stream_for_action
from app.core.context_loader import CandidateContext
from app.core.memory import add_turn
from app.models.session import InterviewSession, TurnRecord
from app.services.tts_service import synthesize_stream
from app.utils.latency import LatencyTracker

logger = logging.getLogger(__name__)

SendFn = Callable[[dict], Awaitable[None]]


class InterviewerOutputChannel:
    def __init__(
        self,
        send: SendFn,
        session: InterviewSession,
        ctx: CandidateContext,
    ) -> None:
        self._send = send
        self._session = session
        self._ctx = ctx
        self._queue: asyncio.Queue[CoachingAction] = asyncio.Queue()
        self._consumer: asyncio.Task | None = None
        self._current: asyncio.Task | None = None
        self._stopped = False

    # ── lifecycle ─────────────────────────────────────────────────────────

    def start(self) -> None:
        if self._consumer is None:
            self._consumer = asyncio.create_task(self._consume())

    async def stop(self) -> None:
        self._stopped = True
        if self._current and not self._current.done():
            self._current.cancel()
        if self._consumer and not self._consumer.done():
            self._consumer.cancel()
            try:
                await self._consumer
            except (asyncio.CancelledError, Exception):
                pass

    # ── enqueue / cancel ──────────────────────────────────────────────────

    async def enqueue(self, action: CoachingAction) -> None:
        if action.kind == ActionKind.STAY_SILENT:
            return
        if action.urgency == Urgency.INTERRUPT:
            self.cancel_current()
        await self._queue.put(action)

    def cancel_current(self) -> None:
        if self._current and not self._current.done():
            self._current.cancel()

    # ── consumer ──────────────────────────────────────────────────────────

    async def _consume(self) -> None:
        while not self._stopped:
            try:
                action = await self._queue.get()
            except asyncio.CancelledError:
                break
            self._current = asyncio.create_task(self._render(action))
            try:
                await self._current
            except asyncio.CancelledError:
                logger.info("Speech cancelled mid-stream: kind=%s", action.kind)
            except Exception as exc:
                logger.error("Speech rendering failed: %s", exc, exc_info=True)
            finally:
                self._current = None

    # ── rendering one action ──────────────────────────────────────────────

    async def _render(self, action: CoachingAction) -> None:
        client_kind = action.client_kind
        tracker = LatencyTracker(session_id=self._session.session_id)
        tracker.mark_speech_end()
        tracker.mark_question_selected()

        # Send a "starting" frame so the UI can show the right card type even
        # before the first text token. Mirrors selected_question for chat
        # turns; cheap to ignore on old clients.
        await self._send({
            "type": "interviewer_intent",
            "kind": client_kind,
            "action": action.kind.value,
            "source": action.source,
            "payload": {k: v for k, v in action.payload.items() if k != "transcript"},
        })

        full_parts: list[str] = []
        first_token = True
        async for delta in stream_for_action(action, self._session, self._ctx):
            if first_token:
                tracker.mark_first_token()
                first_token = False
            full_parts.append(delta)
            await self._send({
                "type": "interviewer_text_delta",
                "delta": delta,
                "is_final": False,
                "kind": client_kind,
                "action": action.kind.value,
            })

        full_text = "".join(full_parts).strip()

        # Always send the final marker so the client can close the bubble
        # cleanly even when nothing was generated.
        await self._send({
            "type": "interviewer_text_delta",
            "delta": "",
            "is_final": True,
            "kind": client_kind,
            "action": action.kind.value,
        })

        if not full_text:
            return

        # TTS streaming. Best-effort — text already landed.
        first_audio = True
        try:
            async for audio_chunk in synthesize_stream(full_text):
                if not audio_chunk:
                    continue
                if first_audio:
                    tracker.mark_first_audio()
                    first_audio = False
                await self._send({
                    "type": "interviewer_audio_chunk",
                    "data": base64.b64encode(audio_chunk).decode("utf-8"),
                })
            await self._send({"type": "interviewer_audio_complete"})
        except Exception as exc:
            logger.warning("TTS failed for action=%s: %s", action.kind, exc)

        # Memory: every spoken action becomes an interviewer turn.
        phase_name = (
            self._session.current_phase.name if self._session.current_phase else "UNKNOWN"
        )
        add_turn(
            self._session,
            TurnRecord(
                speaker="interviewer",
                transcript=full_text,
                phase=phase_name,
            ),
        )

        tracker.mark_turn_complete()
        try:
            await self._send({"type": "latency_metrics", **tracker.to_dict()})
        except Exception:
            pass
