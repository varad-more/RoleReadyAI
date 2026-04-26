"""
ResponseGenerator — generates the final interviewer message.
Streams response text as soon as possible.
Enforces ghostwriting guardrail.
"""
from __future__ import annotations

import logging
import re
from collections.abc import AsyncGenerator

from app.core.context_loader import CandidateContext
from app.core.memory import build_context_block
from app.features.live_code_review import format_latest_code_block
from app.models.session import InterviewSession, SessionMode
from app.services.openai_service import chat, chat_stream
from app.utils.prompts import get_prompt

logger = logging.getLogger(__name__)

# Ghostwriting detection patterns
_GHOSTWRITE_PATTERNS = [
    r"just tell me what to say",
    r"give me (the |a |an )?answer",
    r"what should i say",
    r"write (it|this|me) (for me|out|up)",
    r"tell me (the |a )?answer",
    r"give me (a |the )?sample",
    r"give me (a |the )?template",
    r"can you (just )?(write|answer|give)",
    r"write (me )?(a |the |my )?(good |perfect |sample |example )?answer",
    r"answer for me",
    r"write my answer",
    r"what (should|would) (i|you) say",
    r"how (should|do) i answer",
    r"(show|tell) me (how to answer|what to say|the answer)",
    r"give me (something|a response|a reply) (to say|i can say|i can use)",
]
_GHOSTWRITE_RE = re.compile("|".join(_GHOSTWRITE_PATTERNS), re.IGNORECASE)

# Candidate question detection patterns
_QUESTION_WORDS = [
    r"^what\b",
    r"^how\b",
    r"^why\b",
    r"^when\b",
    r"^where\b",
    r"^can\b",
    r"^could\b",
    r"^would\b",
    r"^should\b",
    r"^is\b",
    r"^are\b",
    r"^do\b",
    r"^does\b",
]
_QUESTION_WORD_RE = re.compile("|".join(_QUESTION_WORDS), re.IGNORECASE)

# Rhetorical question patterns (questions followed by answers - should NOT trigger question mode)
_RHETORICAL_PATTERNS = [
    r"\?\s+(well|so|i would|i think|first|basically|essentially)",
]
_RHETORICAL_RE = re.compile("|".join(_RHETORICAL_PATTERNS), re.IGNORECASE)


def is_ghostwriting_attempt(transcript: str) -> bool:
    return bool(_GHOSTWRITE_RE.search(transcript))


def is_candidate_question(transcript: str) -> bool:
    """
    Detect if the candidate is asking a question to the interviewer.
    
    Returns True if:
    - Transcript ends with '?'
    - Transcript starts with a question word (what, how, why, can, should, etc.)
    - NOT a rhetorical question (e.g., "How would I...? Well, I would...")
    
    Returns False for:
    - Declarative statements
    - Rhetorical questions within answers
    - Self-questioning patterns
    
    Examples:
        >>> is_candidate_question("Can you clarify what you mean by scalability?")
        True
        >>> is_candidate_question("What's the expected time complexity?")
        True
        >>> is_candidate_question("I would use a hash map.")
        False
        >>> is_candidate_question("How would I approach this? Well, first I would...")
        False
    """
    transcript = transcript.strip()
    
    # Must end with '?'
    if not transcript.endswith('?'):
        return False
    
    # Must start with a question word
    if not _QUESTION_WORD_RE.search(transcript):
        return False
    
    # Must NOT be a rhetorical question (question followed by answer)
    if _RHETORICAL_RE.search(transcript):
        return False
    
    return True


async def generate_response(
    session: InterviewSession,
    context: CandidateContext,
    selected_question: str,
    final_transcript: str,
) -> str:
    """
    Generate the full interviewer response (non-streaming).
    Enforces ghostwriting guardrail.
    """
    if is_ghostwriting_attempt(final_transcript):
        return _ghostwriting_refusal(session.mode)

    system_prompt = _build_system_prompt(session, context)
    user_content = _build_user_content(session, selected_question, final_transcript)

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]

    return await chat(messages, temperature=0.7, max_tokens=300)


async def generate_response_stream(
    session: InterviewSession,
    context: CandidateContext,
    selected_question: str,
    final_transcript: str,
) -> AsyncGenerator[str, None]:
    """
    Stream the interviewer response token by token.
    Enforces ghostwriting guardrail before streaming.
    """
    if is_ghostwriting_attempt(final_transcript):
        refusal = _ghostwriting_refusal(session.mode)
        # Stream the refusal word by word for consistent UX
        for word in refusal.split():
            yield word + " "
        return

    system_prompt = _build_system_prompt(session, context)
    user_content = _build_user_content(session, selected_question, final_transcript)

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]

    # Use the fast model (gpt-4o-mini by default) for the streaming reply.
    # Time-to-first-token on gpt-4o is ~1–3s; on the mini it's ~300–700ms.
    # The interviewer turn is short (≤200 tokens), so the larger model is
    # not worth the latency. Set OPENAI_INTERVIEW_MODEL to override.
    import os as _os
    interview_model = _os.getenv(
        "OPENAI_INTERVIEW_MODEL",
        _os.getenv("OPENAI_FAST_MODEL", "gpt-4o-mini"),
    )
    async for delta in chat_stream(
        messages,
        model=interview_model,
        temperature=0.7,
        max_tokens=200,
    ):
        yield delta


async def generate_direct_answer_stream(
    session: InterviewSession,
    context: CandidateContext,
    final_transcript: str,
) -> AsyncGenerator[str, None]:
    """
    Generate a direct answer to a candidate's question without follow-up generation.
    
    This function is called when the candidate asks a question to the interviewer
    (e.g., "Can you clarify what you mean by scalability?") instead of answering.
    
    Unlike generate_response_stream, this does NOT require a selected_question parameter
    because we're answering the candidate's question directly, not asking a follow-up.
    
    Args:
        session: The interview session
        context: Candidate and role context
        final_transcript: The candidate's question
    
    Yields:
        str: Response text deltas
    """
    interviewer_prompt = get_prompt("interviewer")
    phase_name = session.current_phase.name if session.current_phase else "INTERVIEW"
    
    system_prompt = f"""{interviewer_prompt}

## Session context
Session type: {session.session_type.value}
Mode: {session.mode.value}
Current phase: {phase_name}
Company: {session.company}
Role: {session.role_type}

## Candidate & role context
{context.to_prompt_block()}

## Conversation history
{build_context_block(session)}

## Special instruction
The candidate just asked you a question. Answer their question directly and helpfully.
Keep your answer concise (1-3 sentences). Don't give away too much - maintain interview realism.
After answering, you can optionally ask if they're ready to continue, but don't ask a new interview question yet."""

    user_content = f"""The candidate asked:
{final_transcript}

Answer their question directly. Be helpful but maintain interview realism."""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]

    import os as _os
    interview_model = _os.getenv(
        "OPENAI_INTERVIEW_MODEL",
        _os.getenv("OPENAI_FAST_MODEL", "gpt-4o-mini"),
    )
    async for delta in chat_stream(
        messages,
        model=interview_model,
        temperature=0.7,
        max_tokens=200,
    ):
        yield delta


# ── Helpers ───────────────────────────────────────────────────────────────────

def _build_system_prompt(session: InterviewSession, context: CandidateContext) -> str:
    interviewer_prompt = get_prompt("interviewer")
    phase_name = session.current_phase.name if session.current_phase else "INTERVIEW"

    return f"""{interviewer_prompt}

## Session context
Session type: {session.session_type.value}
Mode: {session.mode.value}
Current phase: {phase_name}
Company: {session.company}
Role: {session.role_type}

## Candidate & role context
{context.to_prompt_block()}

## Conversation history
{build_context_block(session)}"""


def _build_user_content(
    session: InterviewSession,
    selected_question: str,
    final_transcript: str,
) -> str:
    code_context = format_latest_code_block(session, "Current Candidate Code")

    return f"""Candidate just said:
{final_transcript}
{code_context}

Selected follow-up question to ask:
{selected_question}

Generate your interviewer response. Keep it short and natural."""


def _ghostwriting_refusal(mode: SessionMode) -> str:
    if mode == SessionMode.LEARNING:
        return (
            "I'm not going to give you the answer — you'll learn faster by working through it yourself. "
            "Here's a nudge: think about a specific situation from your experience. "
            "What's the first thing that comes to mind?"
        )
    else:
        return "That's not how this works. Take your time and answer the question."
