"""Works through the stored events.

Nothing here can lose an event: it stays in the table until it is DONE or FAILED, and a
crash in the middle leaves it WORKING, which the next pass turns back into PENDING. The
price is that the workflow can see an event twice, so handling must be safe to repeat.

Order: a run's bank joins, start and end are handled one after another, at once. All other
events only wait until the run's clock is known, and then run side by side. New messages
may not take every place, because reading them is slow and results of freezes are urgent.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ports import City, CityError
from app.infrastructure.city.mapping import to_time
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import InboxEvent, Run
from app.observability.redaction import safe_error
from app.workers.clock import CityClock
from app.workers.handler_port import Handler
from app.workers.loops import Signal, TaskPool
from app.workers.outbox import RECHECK, Outbox, record_result

log = logging.getLogger(__name__)

IN_ORDER = frozenset({"BANK_JOINED", "RUN_STARTED", "RUN_ENDED"})
NO_USE_REPEATING = frozenset({"TOKEN_INVALID", "RUN_FINISHED", "RUN_NOT_FOUND"})
TRIES = 3
TRIES_TO_JOIN = 10  # the clock never starts while one bank is not connected
LONGEST_HANDLING_SECONDS = 120
UNMATCHED_RESULT_MINUTES = 10  # city minutes; then nothing of ours can still turn out to own it


class NotMatchedYet(Exception):
    """A result came before we learned which action it belongs to. Not a failure: wait."""


@dataclass(frozen=True, slots=True)
class Waiting:
    """An event that could be handled now, without its content."""

    id: int
    run_id: uuid.UUID
    kind: str
    run_has_clock: bool


class InboxDispatcher:
    """Gives each stored event to the workflow once its turn has come, and tries failures again."""

    def __init__(
        self,
        database: Database,
        city: City,
        handler: Handler,
        outbox: Outbox,
        *,
        signal: Signal | None = None,
        concurrency: int = 8,
    ) -> None:
        """`concurrency` is how many events may be handled side by side."""
        self._database = database
        self._city = city
        self._handler = handler
        self._outbox = outbox
        self._signal = signal or Signal()
        self._places = concurrency
        self._places_for_messages = max(1, concurrency - 2)
        self._tasks = TaskPool()
        self._active: dict[int, Waiting] = {}
        self._not_before: dict[int, float] = {}

    def wake(self) -> None:
        """There is a new event: don't wait for the next pass."""
        self._signal.set()

    async def run(self) -> None:
        """Works until it is cancelled. Looks once a second even when nobody wakes it."""
        while True:
            await self.step()
            await self._signal.wait(1.0)

    async def step(self) -> None:
        """Starts every event that may start now. Does not wait for them to finish."""
        for event in await self._waiting():
            if self._may_start(event):
                self._active[event.id] = event
                self._tasks.start(event.id, self._work(event))

    async def drain(self, seconds: float) -> None:
        """Before shutdown: lets events that are being handled finish."""
        await self._tasks.drain(seconds)

    # --- Choosing ------------------------------------------------------------------------

    async def _waiting(self) -> list[Waiting]:
        """Tidies up the table, then lists what waits. One transaction, because it runs often."""
        async with self._database.transaction() as session:
            await self._take_back_abandoned(session)
            await _close_ended_runs(session)
            rows = await session.execute(
                select(InboxEvent.id, InboxEvent.run_id, InboxEvent.kind, Run.starts_at)
                .join(Run)
                .where(InboxEvent.status == "PENDING")
                .order_by(Run.created_at, InboxEvent.n)
                .limit(500)
            )
            return [Waiting(i, run, kind, starts is not None) for i, run, kind, starts in rows]

    async def _take_back_abandoned(self, session: AsyncSession) -> None:
        """WORKING, but not by us: left behind by a crash, or by a lost database connection."""
        await session.execute(
            update(InboxEvent)
            .where(InboxEvent.status == "WORKING", InboxEvent.id.not_in(list(self._active)))
            .values(status="PENDING")
            .execution_options(synchronize_session=False)
        )

    def _may_start(self, event: Waiting) -> bool:
        """The ordering rules from the module docstring, for one event."""
        now = asyncio.get_running_loop().time()
        if event.id in self._active or self._not_before.get(event.id, 0.0) > now:
            return False
        if event.kind in IN_ORDER:
            return not any(
                other.run_id == event.run_id and other.kind in IN_ORDER
                for other in self._active.values()
            )
        others = [other.kind for other in self._active.values() if other.kind not in IN_ORDER]
        if event.kind == "MESSAGE" and others.count("MESSAGE") >= self._places_for_messages:
            return False
        return event.run_has_clock and len(others) < self._places

    # --- Handling one event -----------------------------------------------------------------

    async def _work(self, waiting: Waiting) -> None:
        """One event from claim to finish. Afterwards both loops look at once for more."""
        try:
            claimed = await self._claim(waiting.id)
            if claimed is not None:
                await self._handle(*claimed)
        finally:
            del self._active[waiting.id]
            self._signal.set()
            self._outbox.wake()  # the workflow has probably decided on an action

    async def _claim(self, event_id: int) -> tuple[Run, InboxEvent] | None:
        """Marks the event WORKING and loads it. None when somebody else has it already."""
        async with self._database.transaction() as session:
            event = await session.scalar(
                update(InboxEvent)
                .where(InboxEvent.id == event_id, InboxEvent.status == "PENDING")
                .values(status="WORKING", attempts=InboxEvent.attempts + 1)
                .returning(InboxEvent)
            )
            run = await session.get(Run, event.run_id) if event else None
            return (run, event) if run and event else None

    async def _handle(self, run: Run, event: InboxEvent) -> None:
        """Our part, then the workflow's, and the outcome written to the event's row."""
        fields = {"run": str(run.id), "event": event.n, "kind": event.kind}
        try:
            async with asyncio.timeout(LONGEST_HANDLING_SECONDS):
                is_for_workflow = await self._do_our_part(run, event)
                if is_for_workflow:
                    await self._handler.handle(run, event)
        except NotMatchedYet:
            await self._wait_for_match(run, event)
        except Exception as error:
            log.exception("event not handled", extra=fields | {"attempt": event.attempts})
            await self._retry_or_give_up(event, error)
        else:
            await self._set(event, status="DONE", error=None, finished_at=datetime.now(UTC))
            self._not_before.pop(event.id, None)
            log.info("event handled", extra=fields)

    async def _retry_or_give_up(self, event: InboxEvent, error: Exception) -> None:
        """Back to PENDING with a growing pause, or FAILED, where the admin panel shows it."""
        tries = TRIES_TO_JOIN if event.kind == "BANK_JOINED" else TRIES
        hopeless = isinstance(error, CityError) and error.code in NO_USE_REPEATING
        if hopeless or event.attempts >= tries:
            await self._set(
                event, status="FAILED", error=safe_error(error), finished_at=datetime.now(UTC)
            )
        else:
            self._wait(event, min(0.5 * 2 ** (event.attempts - 1), 5.0))
            await self._set(event, status="PENDING", error=safe_error(error))

    async def _wait_for_match(self, run: Run, event: InboxEvent) -> None:
        """Waiting is not a failed try, so it does not count as one."""
        age = datetime.now(UTC) - event.received_at
        patience = CityClock.of(run).real_duration(UNMATCHED_RESULT_MINUTES)
        if age > patience or run.status == "ENDED":
            await self._set(
                event,
                status="FAILED",
                error="No request of ours matches this result.",
                finished_at=datetime.now(UTC),
            )
        else:
            self._wait(event, 1.0)
            await self._set(
                event,
                status="PENDING",
                attempts=event.attempts - 1,
                error="Waiting: we don't know yet which request this result answers.",
            )

    def _wait(self, event: InboxEvent, seconds: float) -> None:
        """Not before this many seconds. Forgetting it in a restart only means trying sooner."""
        self._not_before[event.id] = asyncio.get_running_loop().time() + seconds

    async def _set(self, event: InboxEvent, **values: object) -> None:
        """Updates the event's row."""
        async with self._database.transaction() as session:
            await session.execute(
                update(InboxEvent).where(InboxEvent.id == event.id).values(**values)
            )

    # --- What we do ourselves before the workflow sees the event -------------------------------

    async def _do_our_part(self, run: Run, event: InboxEvent) -> bool:
        """Updates `run` and the outbox. False = this event is of no interest to the workflow."""
        if event.kind == "BANK_JOINED":
            await self._connect(run, event)
        elif event.kind == "RUN_STARTED":
            await self._start_clock(run, event)
        elif event.kind == "RUN_ENDED":
            await self._update_run(run, status="ENDED")
        elif event.kind == "ACTION_RESULT":
            return await self._record_result(run, event)
        return True

    async def _connect(self, run: Run, event: InboxEvent) -> None:
        """Sends the bank's token back, which opens its records to us. Done once per bank."""
        bank, token = event.payload["bank"], event.payload["token"]
        if bank in run.connected_banks:
            return
        await self._city.connect_bank(run.city_run_id, bank, token)
        await self._update_run(run, connected_banks=[*run.connected_banks, bank])
        # The token opens a bank's records and is never needed again, so we don't keep it.
        event.payload = event.payload | {"token": "[used]"}
        await self._set(event, payload=event.payload)

    async def _start_clock(self, run: Run, event: InboxEvent) -> None:
        """Notes when the city's clock started, so city time can be computed from then on."""
        starts_at = to_time(event.payload["starts_at"])
        await self._update_run(
            run,
            status="ENDED" if run.status == "ENDED" else "RUNNING",
            starts_at=starts_at,
            ends_at=to_time(event.payload["ends_at"]),
            seconds_per_minute=int(event.payload["seconds_per_minute"]),
            clock_started_at=event.received_at,
        )
        # When we read this event again after a restart, it was received long after the start.
        # The city then knows better what time it is.
        city_time = to_time((await self._city.run_state(run.city_run_id))["at"])
        clock = CityClock.of(run)
        if abs(city_time - clock.now()) > timedelta(minutes=1):
            since_start = clock.real_duration((city_time - starts_at).total_seconds() / 60)
            await self._update_run(run, clock_started_at=datetime.now(UTC) - since_start)

    async def _update_run(self, run: Run, **values: object) -> None:
        """Changes the row and our copy of it, which the workflow gets next."""
        async with self._database.transaction() as session:
            await session.execute(update(Run).where(Run.id == run.id).values(**values))
        for name, value in values.items():
            setattr(run, name, value)

    async def _record_result(self, run: Run, event: InboxEvent) -> bool:
        """Puts the result on the action it belongs to. True = the workflow should see it."""
        action_id, result = event.payload["action_id"], event.payload["result"]
        async with self._database.transaction() as session:
            action = await record_result(session, run, action_id, result)
        if action is None:
            if not await self._outbox.match_result(run, action_id, result):
                raise NotMatchedYet
            async with self._database.transaction() as session:
                action = await record_result(session, run, action_id, result)
        # Lists we asked for ourselves, to settle a freeze, mean nothing to the workflow.
        return action is not None and not action.idempotency_key.startswith(RECHECK)


async def _close_ended_runs(session: AsyncSession) -> None:
    """Nothing can be done in a run that is over. Worse, its name may already mean a new run
    at the city, and an old message must never cause an action there."""
    await session.execute(
        update(InboxEvent)
        .where(
            InboxEvent.status == "PENDING",
            InboxEvent.kind != "RUN_ENDED",
            InboxEvent.run_id.in_(select(Run.id).where(Run.status == "ENDED")),
        )
        .values(status="FAILED", error="The run ended before this could be handled.")
        .execution_options(synchronize_session=False)
    )
