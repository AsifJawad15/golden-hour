"""Finds events that never reached us and stores them like any other.

Two moments matter. After a restart we read each open run's inbox from the start: a few
kilobytes, and the first events carry the bank tokens that show whether the city still means
the same run by that name. While running, a hole in the numbers that stays open for a few
seconds is fetched, because the city may be waiting to repeat the event or may have given up.
"""

import asyncio
import logging
import uuid
from collections.abc import Iterable

from sqlalchemy import select, update

from app.application.ports import City, CityError
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import InboxEvent, Run
from app.observability.redaction import safe_error
from app.workers.inbox_store import InboxStore
from app.workers.loops import Signal

log = logging.getLogger(__name__)

EVENT_MAY_BE_ON_ITS_WAY_SECONDS = 3.0


class CatchUp:
    """Compares what we have with what the city sent, and fetches the difference."""

    def __init__(
        self, database: Database, city: City, store: InboxStore, city_url: str, signal: Signal
    ) -> None:
        """`signal` wakes the dispatcher when something was fetched."""
        self._database = database
        self._city = city
        self._store = store
        self._city_url = city_url
        self._inbox_signal = signal
        self._unread: set[uuid.UUID] | None = None  # open runs from before the restart
        self._holes: dict[uuid.UUID, tuple[int, float]] = {}  # run -> (last n before it, since)

    async def run(self) -> None:
        """Checks once a second until it is cancelled."""
        while True:
            await self.step()
            await asyncio.sleep(1.0)

    async def step(self) -> None:
        """One check of every open run. A run that can't be read doesn't stop the others."""
        runs = await self._open_runs()
        if self._unread is None:
            self._unread = {run.id for run in runs}
        for run in runs:
            try:
                await self._check(run, self._unread)
            except CityError as error:
                if error.code == "RUN_NOT_FOUND":  # the city was restarted and forgot it
                    await self._end(run)
                else:
                    log.warning(
                        "could not catch up, will try again",
                        extra={"run": str(run.id), "error": safe_error(error)},
                    )

    async def _check(self, run: Run, unread: set[uuid.UUID]) -> None:
        """Reads everything once after a restart; later, only holes that stay open."""
        if run.id in unread:
            await self._fetch(run, after=0)
            unread.discard(run.id)
            return
        last = await self._last_before_hole(run)
        now = asyncio.get_running_loop().time()
        if last is None:
            self._holes.pop(run.id, None)
            return
        known_hole, since = self._holes.get(run.id, (None, now))
        if known_hole != last:
            self._holes[run.id] = (last, now)
        elif now - since >= EVENT_MAY_BE_ON_ITS_WAY_SECONDS:
            self._holes[run.id] = (last, now)
            await self._fetch(run, after=last)

    async def _fetch(self, run: Run, after: int) -> None:
        """Reads the city's inbox after event `after` and stores what we don't have."""
        events = await self._city.events_after(run.city_run_id, after)
        new = [stored.n for stored in await self._store.store_all(events) if stored.is_new]
        if new:
            log.info("missed events fetched", extra={"run": str(run.id), "events": new})
            self._inbox_signal.set()

    async def _last_before_hole(self, run: Run) -> int | None:
        """`last_before_hole` for the events we have of this run."""
        async with self._database.transaction() as session:
            numbers = await session.scalars(
                select(InboxEvent.n).where(InboxEvent.run_id == run.id).order_by(InboxEvent.n)
            )
            return last_before_hole(numbers.all())

    async def _open_runs(self) -> list[Run]:
        """Runs at this city that have not ended, as far as we know."""
        async with self._database.transaction() as session:
            runs = await session.scalars(
                select(Run).where(Run.status != "ENDED", Run.city_url == self._city_url)
            )
            return list(runs.all())

    async def _end(self, run: Run) -> None:
        """Closes a run that the city has forgotten, so nobody asks about it again."""
        log.warning("the city no longer knows this run", extra={"run": str(run.id)})
        async with self._database.transaction() as session:
            await session.execute(update(Run).where(Run.id == run.id).values(status="ENDED"))


def last_before_hole(numbers: Iterable[int]) -> int | None:
    """The last number before the first gap, or None when nothing is missing. Starts at 1."""
    expected = 1
    for n in numbers:
        if n > expected:
            return expected - 1
        expected = n + 1
    return None
