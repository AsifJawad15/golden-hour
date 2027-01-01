"""Gives the workflow a regular turn in every running run.

Some things happen because nothing happens: a temporary freeze is about to end, a caller
does not answer. The workflow checks those in `tick`.
"""

import asyncio
import logging
import uuid

from sqlalchemy import select

from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import Run
from app.observability.redaction import safe_error
from app.workers.handler_port import Handler
from app.workers.loops import TaskPool
from app.workers.outbox import Outbox

log = logging.getLogger(__name__)


class Ticker:
    """Calls the workflow's `tick` for each running run, at a pace that fits the run's speed."""

    def __init__(self, database: Database, handler: Handler, outbox: Outbox) -> None:
        """`outbox` is woken after each tick, because the workflow may have added actions."""
        self._database = database
        self._handler = handler
        self._outbox = outbox
        self._ticks = TaskPool()
        self._next: dict[uuid.UUID, float] = {}
        self.last_error: str | None = None

    async def run(self) -> None:
        """Looks twice a second who is due, until it is cancelled."""
        while True:
            await self.step()
            await asyncio.sleep(0.5)

    async def step(self) -> None:
        """Starts a tick for each running run that is due and has finished its last one."""
        now = asyncio.get_running_loop().time()
        async with self._database.transaction() as session:
            runs = (await session.scalars(select(Run).where(Run.status == "RUNNING"))).all()
        for run in runs:
            if run.id not in self._ticks and self._next.get(run.id, 0.0) <= now:
                self._next[run.id] = now + seconds_between_ticks(run.seconds_per_minute or 0)
                self._ticks.start(run.id, self._tick(run))

    async def drain(self, seconds: float) -> None:
        """Before shutdown: lets running ticks finish."""
        await self._ticks.drain(seconds)

    async def _tick(self, run: Run) -> None:
        """One turn. A failed one is logged, and the next comes as usual."""
        try:
            await self._handler.tick(run)
        except Exception as error:
            self.last_error = safe_error(error)
            log.exception("tick failed", extra={"run": str(run.id)})
        finally:
            self._outbox.wake()


def seconds_between_ticks(seconds_per_minute: float) -> float:
    """Half a city minute, but not so often that it is waste, nor so rarely that it is late."""
    return min(max(seconds_per_minute / 2, 0.5), 5.0)
