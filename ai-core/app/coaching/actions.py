"""
Normalised event/action types that flow through the CoachingLoop.

Keep this file pure data — no I/O, no LLM calls, no asyncio. Triggers and the
output channel both depend on these shapes, so adding fields here ripples to
both sides.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class EventKind(str, Enum):
    """An input the loop reacts to. Modality-agnostic on purpose."""

    UTTERANCE = "utterance"        # candidate said/typed something (final)
    CODE_CHANGE = "code_change"    # editor change after debounce
    HINT_REQUEST = "hint_request"  # candidate clicked "Need a hint?"
    REVIEW_DONE = "review_done"    # live code reviewer returned a result
    PHASE_ADVANCED = "phase_advanced"
    SESSION_END = "session_end"
    TICK = "tick"                  # periodic heartbeat (idle / beats)


@dataclass(frozen=True)
class CandidateEvent:
    kind: EventKind
    payload: dict[str, Any] = field(default_factory=dict)


class ActionKind(str, Enum):
    """An output the speaker channel renders to the candidate."""

    # Candidate-driven
    RESPOND = "respond"                # reply to a candidate utterance
    DIRECT_ANSWER = "direct_answer"    # answer a candidate's question
    NUDGE = "nudge"                    # short, in-character hint

    # Interviewer-initiated (the future-friendly bits)
    RELEASE_TEST_CASE = "release_test_case"
    EXPLAIN_CONCEPT = "explain_concept"
    CHECK_IN = "check_in"

    # Pipeline meta
    STAY_SILENT = "stay_silent"        # explicit no-op so traces are auditable


class Urgency(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    INTERRUPT = "interrupt"  # cancel any in-flight speech (used by voice barge-in)


@dataclass
class CoachingAction:
    kind: ActionKind
    urgency: Urgency = Urgency.NORMAL
    source: str = "system"             # candidate | timer | review | beat
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def client_kind(self) -> str:
        """
        How the front-end should render this action's text.
        Mapped here (not in the speaker) so adding a new ActionKind only
        requires updating one place.
        """
        return _CLIENT_KIND_MAP.get(self.kind, "speech")


_CLIENT_KIND_MAP: dict[ActionKind, str] = {
    ActionKind.RESPOND: "speech",
    ActionKind.DIRECT_ANSWER: "speech",
    ActionKind.NUDGE: "nudge",
    ActionKind.CHECK_IN: "nudge",
    ActionKind.RELEASE_TEST_CASE: "test_case",
    ActionKind.EXPLAIN_CONCEPT: "breakdown",
    ActionKind.STAY_SILENT: "speech",
}
