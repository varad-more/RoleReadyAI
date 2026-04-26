"""
Streaming text generators for each ActionKind.

These are deliberately thin — most reuse the agents that already exist.
The only new generators are the test-case release and the concept breakdown,
both of which fall back gracefully if the LLM call fails.

Each generator returns an async iterator of string deltas. The OutputChannel
collects them, sends `interviewer_text_delta` frames, and pipes the final
text through TTS.
"""
from __future__ import annotations

import logging
import os
from collections.abc import AsyncGenerator

from app.agents.coding_nudge import generate_coding_nudge_stream
from app.agents.followup_selector import select_best_followup
from app.agents.response_generator import (
    generate_direct_answer_stream,
    generate_response_stream,
)
from app.coaching.actions import ActionKind, CoachingAction
from app.core.context_loader import CandidateContext
from app.core.memory import build_context_block
from app.features.live_code_review import format_latest_code_block
from app.models.session import InterviewSession
from app.services.openai_service import chat_stream
from app.utils.prompts import get_prompt

logger = logging.getLogger(__name__)


def _model() -> str:
    return os.getenv(
        "OPENAI_INTERVIEW_MODEL",
        os.getenv("OPENAI_FAST_MODEL", "gpt-4o-mini"),
    )


async def stream_for_action(
    action: CoachingAction,
    session: InterviewSession,
    ctx: CandidateContext,
) -> AsyncGenerator[str, None]:
    """
    Single dispatch point — given an action, yield deltas. The OutputChannel
    is the only caller, and it's intentionally agnostic about which kind it's
    rendering.
    """
    if action.kind == ActionKind.RESPOND:
        async for delta in _stream_respond(action, session, ctx):
            yield delta
    elif action.kind == ActionKind.DIRECT_ANSWER:
        async for delta in generate_direct_answer_stream(
            session=session,
            context=ctx,
            final_transcript=action.payload.get("transcript", ""),
        ):
            yield delta
    elif action.kind in (ActionKind.NUDGE, ActionKind.CHECK_IN):
        reason = action.payload.get("reason", "user_request")
        async for delta in generate_coding_nudge_stream(
            session=session, context=ctx, reason=reason,
        ):
            yield delta
    elif action.kind == ActionKind.RELEASE_TEST_CASE:
        async for delta in _stream_test_case(action, session, ctx):
            yield delta
    elif action.kind == ActionKind.EXPLAIN_CONCEPT:
        async for delta in _stream_breakdown(action, session, ctx):
            yield delta
    else:
        # STAY_SILENT or unknown — emit nothing.
        return


async def _stream_respond(
    action: CoachingAction,
    session: InterviewSession,
    ctx: CandidateContext,
) -> AsyncGenerator[str, None]:
    """
    Standard candidate-utterance reply: pick a follow-up, stream the response.
    Wrapped here so the speaker doesn't reach into agents directly.
    """
    transcript = action.payload.get("transcript", "")
    selected = await select_best_followup(session, transcript)
    action.payload["selected_question"] = selected

    async for delta in generate_response_stream(
        session=session,
        context=ctx,
        selected_question=selected,
        final_transcript=transcript,
    ):
        yield delta


async def _stream_test_case(
    action: CoachingAction,
    session: InterviewSession,
    ctx: CandidateContext,
) -> AsyncGenerator[str, None]:
    angle = action.payload.get("angle", "edge_case")
    phase = session.current_phase.name if session.current_phase else "CODING"

    system_prompt = get_prompt("test_case_release")
    user_content = f"""## Trigger
The interviewer wants to release a test case to push the candidate's thinking.

## Live signals
- Angle requested: {angle}
- Current phase: {phase}
- Latest review status: {(session.latest_code_review or {}).get('status')}

## Recent conversation
{build_context_block(session)}
{format_latest_code_block(session, "Latest candidate code")}

Pick one concrete input matching the angle and pose it conversationally.
Plain prose. One to three sentences."""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]
    try:
        async for delta in chat_stream(
            messages, model=_model(), temperature=0.5, max_tokens=140,
        ):
            yield delta
    except Exception as exc:
        logger.error("Test-case release failed: %s", exc)
        yield "Quick one — what does your code do if the input is empty?"


async def _stream_breakdown(
    action: CoachingAction,
    session: InterviewSession,
    ctx: CandidateContext,
) -> AsyncGenerator[str, None]:
    reason = action.payload.get("reason", "concept_walkthrough")
    phase = session.current_phase.name if session.current_phase else "CODING"

    system_prompt = get_prompt("concept_breakdown")
    user_content = f"""## Trigger
{reason}

## Live signals
- Phase: {phase}
- Review status: {(session.latest_code_review or {}).get('status')}
- Top issue: {((session.latest_code_review or {}).get('issues') or [{{}}])[0]}

## Recent conversation
{build_context_block(session)}
{format_latest_code_block(session, "Latest candidate code")}

Give a short, anchored breakdown. Plain prose. End with an open question."""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]
    try:
        async for delta in chat_stream(
            messages, model=_model(), temperature=0.5, max_tokens=220,
        ):
            yield delta
    except Exception as exc:
        logger.error("Concept breakdown failed: %s", exc)
        yield (
            "Let's pause for a second — walk me through what your code does "
            "step by step on a small input. Where do you think the cost is?"
        )
