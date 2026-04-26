"""
Coaching module — the conductor that decides what the interviewer does next.

The WebSocket handler is intentionally a thin I/O layer. All "what should the
interviewer do?" logic lives here, behind a small set of types:

  - CandidateEvent: a normalised event (utterance, code change, hint request,
    timer tick, review-done, ...). Modality-agnostic, so voice plugs in by
    just feeding the same event type.
  - CoachingAction: a normalised output (respond, nudge, release test case,
    explain concept, ...). The OutputChannel serialises these onto the WS.
  - CoachingLoop: pulls events off a queue, asks triggers to decide on
    actions, hands actions to the OutputChannel.
  - Beats: a per-problem timeline ("at +180s in CODING, release the empty-
    input test case") expressed as data so the session planner can author
    them per problem without touching the loop.
"""

from app.coaching.actions import (
    ActionKind,
    CandidateEvent,
    CoachingAction,
    EventKind,
    Urgency,
)
from app.coaching.beats import Beat, BeatKind, BeatsState, default_coding_beats
from app.coaching.loop import CoachingLoop
from app.coaching.speaker import InterviewerOutputChannel

__all__ = [
    "ActionKind",
    "Beat",
    "BeatKind",
    "BeatsState",
    "CandidateEvent",
    "CoachingAction",
    "CoachingLoop",
    "EventKind",
    "InterviewerOutputChannel",
    "Urgency",
    "default_coding_beats",
]
