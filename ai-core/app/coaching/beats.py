"""
Coding beats — a per-problem timeline of interviewer-initiated moments
(test-case releases, concept breakdowns, planned check-ins) expressed as data.

Beats live alongside the dynamic triggers (idle watchdog, review-flag) but
unlike triggers, beats are *planned*. The session planner can author them
per problem so the loop stays generic.

Each beat fires at most once per session.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from app.coaching.actions import ActionKind, CoachingAction, Urgency
from app.models.session import InterviewSession


class BeatKind(str, Enum):
    RELEASE_TEST_CASE = "release_test_case"
    EXPLAIN_CONCEPT = "explain_concept"
    CHECK_IN = "check_in"


# Gate functions take the live session and return True if the beat is allowed
# to fire right now. Keeps "only fire if review flagged something" readable.
GateFn = Callable[[InterviewSession], bool]


def _always(_: InterviewSession) -> bool:
    return True


def _candidate_has_code(session: InterviewSession) -> bool:
    return bool(session.latest_code.strip())


def _review_needs_attention(session: InterviewSession) -> bool:
    review = session.latest_code_review or {}
    return review.get("status") == "needs_attention"


GATES: dict[str, GateFn] = {
    "always": _always,
    "candidate_has_code": _candidate_has_code,
    "review_needs_attention": _review_needs_attention,
}


@dataclass(frozen=True)
class Beat:
    """A scheduled interviewer moment. Authored once, fires at most once."""

    id: str
    at_phase: str                     # phase name, e.g. "CODING"
    after_seconds_in_phase: int       # earliest time in phase to fire
    kind: BeatKind
    payload: dict                     # test_case dict, concept name, etc.
    gate: str = "always"              # name from GATES
    urgency: Urgency = Urgency.NORMAL


@dataclass
class BeatsState:
    """Tracks which beats have fired and when phases started."""

    beats: list[Beat]
    fired: set[str] = field(default_factory=set)
    phase_started_at: dict[str, float] = field(default_factory=dict)

    def mark_phase_entered(self, phase: str) -> None:
        # Only set the first time we see this phase so re-entry doesn't reset
        # the clock and re-fire beats.
        self.phase_started_at.setdefault(phase, time.time())

    def due_actions(self, session: InterviewSession) -> list[CoachingAction]:
        """Return beats whose schedule + gate currently match. Marks fired."""
        if not session.current_phase:
            return []
        phase_name = session.current_phase.name
        self.mark_phase_entered(phase_name)
        phase_start = self.phase_started_at[phase_name]
        elapsed = time.time() - phase_start

        out: list[CoachingAction] = []
        for beat in self.beats:
            if beat.id in self.fired:
                continue
            if beat.at_phase != phase_name:
                continue
            if elapsed < beat.after_seconds_in_phase:
                continue
            gate = GATES.get(beat.gate, _always)
            if not gate(session):
                continue

            self.fired.add(beat.id)
            out.append(_beat_to_action(beat))
        return out


def _beat_to_action(beat: Beat) -> CoachingAction:
    if beat.kind == BeatKind.RELEASE_TEST_CASE:
        kind = ActionKind.RELEASE_TEST_CASE
    elif beat.kind == BeatKind.EXPLAIN_CONCEPT:
        kind = ActionKind.EXPLAIN_CONCEPT
    else:
        kind = ActionKind.CHECK_IN
    return CoachingAction(
        kind=kind,
        urgency=beat.urgency,
        source="beat",
        payload={**beat.payload, "beat_id": beat.id},
    )


def default_coding_beats() -> list[Beat]:
    """
    Sensible defaults for any coding session — a small, problem-agnostic
    drip that the LLM fills in with concrete test cases or concepts based on
    whatever code the candidate has actually written.

    A future session_planner can replace this with hand-authored, per-problem
    beats. The loop doesn't care where the list came from.
    """
    return [
        Beat(
            id="cb_edge_empty",
            at_phase="CODING",
            after_seconds_in_phase=120,
            kind=BeatKind.RELEASE_TEST_CASE,
            gate="candidate_has_code",
            payload={"angle": "empty_or_minimal_input"},
        ),
        Beat(
            id="cb_explain_struggling",
            at_phase="CODING",
            after_seconds_in_phase=240,
            kind=BeatKind.EXPLAIN_CONCEPT,
            gate="review_needs_attention",
            payload={"reason": "struggling"},
        ),
        Beat(
            id="cb_edge_boundary",
            at_phase="CODING",
            after_seconds_in_phase=300,
            kind=BeatKind.RELEASE_TEST_CASE,
            gate="candidate_has_code",
            payload={"angle": "boundary_or_off_by_one"},
        ),
        Beat(
            id="cb_complexity_check",
            at_phase="COMPLEXITY",
            after_seconds_in_phase=30,
            kind=BeatKind.EXPLAIN_CONCEPT,
            gate="candidate_has_code",
            payload={"reason": "complexity_walkthrough"},
        ),
    ]
