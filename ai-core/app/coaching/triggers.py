"""
Triggers — pure functions that turn (event + session state) into a list of
CoachingActions. Keep them deterministic and side-effect-free; the loop
decides whether to enqueue what they return.

Adding a new "interviewer behaviour" almost always means adding a trigger
here, not editing the loop or the WS handler.
"""
from __future__ import annotations

import logging
import time

from app.agents.response_generator import (
    is_candidate_question,
    is_ghostwriting_attempt,
)
from app.coaching.actions import (
    ActionKind,
    CandidateEvent,
    CoachingAction,
    EventKind,
    Urgency,
)
from app.coaching.beats import BeatsState
from app.models.session import InterviewSession

logger = logging.getLogger(__name__)


# How long the candidate can be silent (no chat, no code change) before the
# loop fires a CHECK_IN. Mirrors the old front-end watchdog so behaviour
# doesn't visibly change when we move it server-side.
IDLE_SECONDS = 60.0
IDLE_COOLDOWN_SECONDS = 90.0


class IdleWatchdogState:
    """Tracks the last time the candidate did anything and the last nudge."""

    def __init__(self) -> None:
        now = time.time()
        self.last_candidate_activity_at = now
        self.last_check_in_at = 0.0

    def mark_activity(self) -> None:
        self.last_candidate_activity_at = time.time()

    def mark_check_in(self) -> None:
        self.last_check_in_at = time.time()

    def is_due(self) -> bool:
        now = time.time()
        idle_for = now - self.last_candidate_activity_at
        since_last = now - self.last_check_in_at
        return idle_for >= IDLE_SECONDS and since_last >= IDLE_COOLDOWN_SECONDS


def decide(
    event: CandidateEvent,
    session: InterviewSession,
    beats_state: BeatsState,
    idle_state: IdleWatchdogState,
) -> list[CoachingAction]:
    """
    Map an event onto zero or more CoachingActions. Order in the returned
    list is the order they will be spoken.
    """
    if event.kind == EventKind.UTTERANCE:
        idle_state.mark_activity()
        return _from_utterance(event, session)

    if event.kind == EventKind.CODE_CHANGE:
        idle_state.mark_activity()
        return []  # Code changes themselves don't trigger speech; the review does.

    if event.kind == EventKind.HINT_REQUEST:
        idle_state.mark_activity()
        return [
            CoachingAction(
                kind=ActionKind.NUDGE,
                urgency=Urgency.NORMAL,
                source="candidate",
                payload={"reason": event.payload.get("reason", "user_request")},
            )
        ]

    if event.kind == EventKind.REVIEW_DONE:
        # Review-done is informational — beats and the suggest-nudge banner
        # in the UI handle the response. The loop deliberately does NOT
        # auto-speak on every review, because that would flood the candidate.
        return []

    if event.kind == EventKind.PHASE_ADVANCED:
        beats_state.mark_phase_entered(event.payload.get("phase", ""))
        return []

    if event.kind == EventKind.TICK:
        return _from_tick(session, beats_state, idle_state)

    return []


def _from_utterance(
    event: CandidateEvent,
    session: InterviewSession,
) -> list[CoachingAction]:
    transcript = (event.payload.get("transcript") or "").strip()
    if not transcript:
        return [CoachingAction(kind=ActionKind.STAY_SILENT, source="candidate")]

    if is_ghostwriting_attempt(transcript):
        # Routed through RESPOND so the existing ghostwriting refusal in
        # generate_response_stream still fires — keeps one source of truth.
        return [
            CoachingAction(
                kind=ActionKind.RESPOND,
                source="candidate",
                payload={"transcript": transcript, "ghostwriting": True},
            )
        ]

    if is_candidate_question(transcript):
        return [
            CoachingAction(
                kind=ActionKind.DIRECT_ANSWER,
                source="candidate",
                payload={"transcript": transcript},
            )
        ]

    return [
        CoachingAction(
            kind=ActionKind.RESPOND,
            source="candidate",
            payload={"transcript": transcript},
        )
    ]


def _from_tick(
    session: InterviewSession,
    beats_state: BeatsState,
    idle_state: IdleWatchdogState,
) -> list[CoachingAction]:
    """Beats first, then the idle watchdog. Beats are planned; idle is reactive."""
    actions: list[CoachingAction] = []

    actions.extend(beats_state.due_actions(session))

    if idle_state.is_due():
        idle_state.mark_check_in()
        actions.append(
            CoachingAction(
                kind=ActionKind.CHECK_IN,
                source="timer",
                payload={"reason": "idle"},
            )
        )

    return actions
