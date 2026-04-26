"""
Conversation memory — rolling summary and transcript management.
Keeps the LLM context window lean by summarising older turns.
"""
from __future__ import annotations

import asyncio
import logging
import os

from app.models.session import InterviewSession, TurnRecord

logger = logging.getLogger(__name__)

# Summarise when turn history exceeds this length
SUMMARY_TRIGGER_TURNS = 16
TURNS_TO_KEEP_VERBATIM = 8

# One in-flight summariser per session. Prevents two concurrent calls trying
# to mutate turn_history at the same time when turns land back-to-back.
_summary_locks: dict[str, asyncio.Lock] = {}


def add_turn(session: InterviewSession, turn: TurnRecord) -> None:
    """Append a turn and schedule background summarisation when needed."""
    session.turn_history.append(turn)
    if len(session.turn_history) >= SUMMARY_TRIGGER_TURNS:
        _schedule_summarise(session)


def _schedule_summarise(session: InterviewSession) -> None:
    """
    Kick off async LLM summarisation in the background. If we're not inside
    an event loop (e.g. a sync test path), fall back to the deterministic
    truncation immediately so memory still bounds.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _truncate_only(session)
        return
    loop.create_task(_async_summarise(session))


async def _async_summarise(session: InterviewSession) -> None:
    """LLM-compacted summary; falls back to truncation on error."""
    lock = _summary_locks.setdefault(session.session_id, asyncio.Lock())
    async with lock:
        if len(session.turn_history) <= TURNS_TO_KEEP_VERBATIM:
            return

        old_turns = session.turn_history[:-TURNS_TO_KEEP_VERBATIM]
        old_text = _format_turns(old_turns)

        try:
            new_summary = await _llm_compact(session.conversation_summary, old_text)
        except Exception as exc:
            logger.warning(
                "Summary LLM failed (session=%s): %s — falling back to truncation",
                session.session_id, exc,
            )
            _truncate_only(session)
            return

        # Re-check length under the lock — another turn may have landed while
        # the LLM was running. Drop only the turns we actually summarised.
        cutoff = len(session.turn_history) - TURNS_TO_KEEP_VERBATIM
        cutoff = min(cutoff, len(old_turns))
        if cutoff > 0:
            session.turn_history = session.turn_history[cutoff:]
        session.conversation_summary = new_summary

        logger.debug(
            "Memory summarised: session=%s kept=%d compacted=%d",
            session.session_id, len(session.turn_history), cutoff,
        )


async def _llm_compact(prior_summary: str, new_old_text: str) -> str:
    """Single LLM call; small model, low temp, tight cap."""
    from app.services.openai_service import chat  # lazy to avoid cycle in tests

    system = (
        "You compact interview transcripts into a faithful, neutral summary. "
        "Preserve concrete decisions, signals about the candidate's approach, "
        "what they got right and wrong, and any test cases or concepts already "
        "discussed. Drop pleasantries. Output plain prose, ≤180 words, no lists."
    )
    user = f"""## Existing summary
{prior_summary or "(none)"}

## New older turns to fold in
{new_old_text}

Return the merged summary as a single paragraph."""

    model = os.getenv(
        "OPENAI_SUMMARY_MODEL",
        os.getenv("OPENAI_FAST_MODEL", "gpt-4o-mini"),
    )
    text = await chat(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        model=model,
        temperature=0.2,
        max_tokens=320,
    )
    return text.strip() or prior_summary


def _truncate_only(session: InterviewSession) -> None:
    """Deterministic, no-LLM fallback — what add_turn used to do inline."""
    if len(session.turn_history) <= TURNS_TO_KEEP_VERBATIM:
        return
    old_turns = session.turn_history[:-TURNS_TO_KEEP_VERBATIM]
    session.turn_history = session.turn_history[-TURNS_TO_KEEP_VERBATIM:]
    old_text = _format_turns(old_turns)
    if session.conversation_summary:
        session.conversation_summary += f"\n\n[Earlier exchange]\n{old_text}"
    else:
        session.conversation_summary = f"[Earlier exchange]\n{old_text}"


def _format_turns(turns: list[TurnRecord]) -> str:
    return "\n".join(
        f"{'Candidate' if t.speaker == 'candidate' else 'Interviewer'}: {t.transcript}"
        for t in turns
    )


def build_context_block(session: InterviewSession) -> str:
    """
    Build the full context block for LLM prompts:
    rolling summary + recent verbatim turns.
    """
    parts = []

    if session.conversation_summary:
        parts.append(f"## Conversation Summary (earlier)\n{session.conversation_summary}")

    recent = session.formatted_transcript(last_n=TURNS_TO_KEEP_VERBATIM)
    if recent:
        parts.append(f"## Recent Conversation\n{recent}")

    return "\n\n".join(parts)
