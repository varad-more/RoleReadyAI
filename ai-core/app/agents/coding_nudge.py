"""
CodingNudge — generates a short, in-character interviewer nudge during a
live coding session. Streams the response so the WebSocket can pipe deltas +
TTS exactly like a normal turn.

Triggered by:
  - explicit candidate request ("Need a hint?" button → request_nudge event)
  - server-side idle detection (no code change + no chat for N seconds)
  - high-severity issue from the live code reviewer

Stays cheap: small model, ≤80 tokens out, system prompt does the heavy lifting.
"""
from __future__ import annotations

import logging
import os
import time
from collections.abc import AsyncGenerator
from typing import Any

from app.core.context_loader import CandidateContext
from app.core.memory import build_context_block
from app.features.live_code_review import format_latest_code_block
from app.models.session import InterviewSession
from app.services.openai_service import chat_stream
from app.utils.prompts import get_prompt

logger = logging.getLogger(__name__)

# Nudge categories the trigger surfaces to the prompt — keeps the LLM on-track
# without us hand-writing the whole nudge ourselves.
NUDGE_REASONS = {
    "user_request": "The candidate explicitly asked for a hint.",
    "idle": "The candidate has been silent and has not changed code recently.",
    "review_flag": "The live code reviewer just flagged a high-severity issue.",
    "drift": "The candidate's actions don't match the current phase.",
}


def build_nudge_signals(session: InterviewSession, reason: str) -> dict[str, Any]:
    """
    Bundle the runtime signals the nudge prompt needs. Pure function — keeps
    the websocket handler readable and the prompt-building testable.
    """
    review = session.latest_code_review or {}
    last_snapshot_ts = (
        session.code_snapshots[-1].get("timestamp") if session.code_snapshots else None
    )
    seconds_since_code_change = (
        round(time.time() - last_snapshot_ts, 1) if last_snapshot_ts else None
    )
    last_turn = session.turn_history[-1] if session.turn_history else None

    return {
        "reason": reason,
        "phase": session.current_phase.name if session.current_phase else "CODING",
        "seconds_since_code_change": seconds_since_code_change,
        "review_status": review.get("status"),
        "review_summary": review.get("summary"),
        "review_top_issue": (review.get("issues") or [{}])[0],
        "last_speaker": last_turn.speaker if last_turn else None,
        "last_transcript": last_turn.transcript[:200] if last_turn else None,
    }


async def generate_coding_nudge_stream(
    session: InterviewSession,
    context: CandidateContext,
    reason: str = "user_request",
) -> AsyncGenerator[str, None]:
    """
    Stream a single short nudge. Yields text deltas; caller is responsible for
    forwarding to the client and synthesising TTS.
    """
    signals = build_nudge_signals(session, reason)
    reason_blurb = NUDGE_REASONS.get(reason, NUDGE_REASONS["user_request"])

    system_prompt = get_prompt("coding_nudge")

    code_block = format_latest_code_block(session, "Latest candidate code")
    history_block = build_context_block(session)

    user_content = f"""## Trigger
{reason_blurb}

## Live signals
- Phase: {signals['phase']}
- Seconds since last code change: {signals['seconds_since_code_change']}
- Latest review status: {signals['review_status']}
- Latest review summary: {signals['review_summary']}
- Top flagged issue: {signals['review_top_issue']}
- Last speaker in chat: {signals['last_speaker']}
- Last thing they said: {signals['last_transcript']}

## Recent conversation
{history_block}
{code_block}

Write the next nudge. Plain prose. One or two sentences. Stay in character."""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]

    model = os.getenv(
        "OPENAI_INTERVIEW_MODEL",
        os.getenv("OPENAI_FAST_MODEL", "gpt-4o-mini"),
    )

    async for delta in chat_stream(
        messages,
        model=model,
        temperature=0.6,
        max_tokens=120,
    ):
        yield delta
