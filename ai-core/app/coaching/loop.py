"""
CoachingLoop — owns the per-session event queue and the ticker.

The loop is a thin glue layer: it turns events into actions (via triggers)
and hands those actions to the speaker. It does not generate text and does
not touch the WebSocket.

Concurrency model:
  - One loop per session, one consumer task on the event queue.
  - One ticker task that pushes EventKind.TICK every TICK_INTERVAL_SECONDS.
  - One speaker task (inside InterviewerOutputChannel) that serialises
    actions into the WebSocket.

Adding a new behaviour:
  - One-shot, candidate-driven → emit a CoachingAction from triggers.decide.
  - Time-based / planned → add a Beat to the BeatsState.
  - Continuous monitor → add a new ticker that enqueues a TICK with extra
    payload (e.g. EventKind.REVIEW_DONE already follows this shape).
"""
from __future__ import annotations

import asyncio
import logging

from app.coaching.actions import CandidateEvent, EventKind
from app.coaching.beats import BeatsState, default_coding_beats
from app.coaching.speaker import InterviewerOutputChannel
from app.coaching.triggers import IdleWatchdogState, decide
from app.core.context_loader import CandidateContext
from app.core.memory import add_turn
from app.models.session import InterviewSession, SessionType, TurnRecord

logger = logging.getLogger(__name__)

TICK_INTERVAL_SECONDS = 5.0


class CoachingLoop:
    def __init__(
        self,
        session: InterviewSession,
        ctx: CandidateContext,
        speaker: InterviewerOutputChannel,
    ) -> None:
        self._session = session
        self._ctx = ctx
        self._speaker = speaker
        self._events: asyncio.Queue[CandidateEvent] = asyncio.Queue()
        self._consumer_task: asyncio.Task | None = None
        self._ticker_task: asyncio.Task | None = None
        self._stopped = False

        beats = default_coding_beats() if _is_coding(session) else []
        self._beats_state = BeatsState(beats=beats)
        self._idle_state = IdleWatchdogState()

    # ── lifecycle ─────────────────────────────────────────────────────────

    def start(self) -> None:
        self._speaker.start()
        if self._consumer_task is None:
            self._consumer_task = asyncio.create_task(self._consume())
        if self._ticker_task is None:
            self._ticker_task = asyncio.create_task(self._tick_forever())

    async def stop(self) -> None:
        self._stopped = True
        for task in (self._ticker_task, self._consumer_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        await self._speaker.stop()

    # ── public submit API used by the WS handler ──────────────────────────

    async def submit(self, event: CandidateEvent) -> None:
        # Record candidate utterances in memory immediately so the next
        # action's prompt sees them (the speaker only records *interviewer*
        # turns).
        if event.kind == EventKind.UTTERANCE:
            transcript = (event.payload.get("transcript") or "").strip()
            if transcript:
                phase_name = (
                    self._session.current_phase.name
                    if self._session.current_phase
                    else "UNKNOWN"
                )
                add_turn(
                    self._session,
                    TurnRecord(
                        speaker="candidate",
                        transcript=transcript,
                        phase=phase_name,
                    ),
                )
        await self._events.put(event)

    # ── internals ─────────────────────────────────────────────────────────

    async def _consume(self) -> None:
        while not self._stopped:
            try:
                event = await self._events.get()
            except asyncio.CancelledError:
                break
            try:
                actions = decide(event, self._session, self._beats_state, self._idle_state)
            except Exception as exc:
                logger.error("decide() raised: %s", exc, exc_info=True)
                continue
            for action in actions:
                await self._speaker.enqueue(action)

    async def _tick_forever(self) -> None:
        try:
            while not self._stopped:
                await asyncio.sleep(TICK_INTERVAL_SECONDS)
                await self._events.put(CandidateEvent(kind=EventKind.TICK))
        except asyncio.CancelledError:
            return


def _is_coding(session: InterviewSession) -> bool:
    if session.session_type in (
        SessionType.CODING_PRACTICE,
        SessionType.FULL_INTERVIEW,
    ):
        return True
    # Fall back to phase-name detection so a custom session that contains a
    # CODING phase still gets the beats.
    if session.session_plan:
        return any("CODING" in p.name.upper() for p in session.session_plan.phases)
    return False
