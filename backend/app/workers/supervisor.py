"""Starts, watches and stops the background loops.

A loop that crashes is started again after a second: its state is in the database, so a
fresh start is always safe. On shutdown, running work gets a few seconds to finish; what is
cut off is picked up by the next process.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from app.application.ports import City
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import InboxEvent, OutboxAction, Run
from app.observability.redaction import safe_error
from app.workers.catch_up import CatchUp
from app.workers.handler_port import ActionChanged, Handler
from app.workers.inbox import InboxDispatcher
from app.workers.inbox_store import InboxStore
from app.workers.loops import Signal
from app.workers.outbox import Outbox
from app.workers.ticker import Ticker

log = logging.getLogger(__name__)

SECONDS_TO_FINISH = 8.0
STUCK_AFTER_SECONDS = 60.0  # an event this old and still waiting means something is wrong


@dataclass(slots=True)
class LoopState:
    """How one loop is doing, for the health endpoint."""

    restarts: int = 0
    last_error: str | None = None
    last_error_at: datetime | None = None
    task: asyncio.Task[None] | None = field(default=None, repr=False)


class Supervisor:
    """Owns the workers. `store` and `wake_inbox` are what the event endpoint needs."""

    def __init__(
        self,
        database: Database,
        city: City,
        handler: Handler,
        on_action_changed: ActionChanged,
        *,
        city_url: str,
        concurrency: int = 8,
    ) -> None:
        """Builds the workers and connects them. Nothing runs before `start`."""
        self._database = database
        inbox_signal = Signal()
        self.store = InboxStore(database, city_url)
        self._outbox = Outbox(
            database, city, on_action_changed, inbox_signal=inbox_signal, concurrency=concurrency
        )
        self._inbox = InboxDispatcher(
            database, city, handler, self._outbox, signal=inbox_signal, concurrency=concurrency
        )
        self._catch_up = CatchUp(database, city, self.store, city_url, inbox_signal)
        self._ticker = Ticker(database, handler, self._outbox)
        self._loops: dict[str, Callable[[], Awaitable[None]]] = {
            "inbox": self._inbox.run,
            "outbox": self._run_outbox,
            "catch_up": self._catch_up.run,
            "ticker": self._ticker.run,
        }
        self._states = {name: LoopState() for name in self._loops}
        self._recovered = False

    def wake_inbox(self) -> None:
        """An event was stored: handle it now."""
        self._inbox.wake()

    def wake_outbox(self) -> None:
        """For code outside an event or a tick that adds an `OutboxAction`."""
        self._outbox.wake()

    async def start(self) -> None:
        """Starts every loop and returns at once."""
        for name, loop in self._loops.items():
            self._states[name].task = asyncio.create_task(self._keep_running(name, loop))

    async def stop(self) -> None:
        """Stops taking new work, then gives running work a few seconds to finish."""
        for state in self._states.values():
            if state.task:
                state.task.cancel()
                with suppress(asyncio.CancelledError):
                    await state.task
        await asyncio.gather(
            self._inbox.drain(SECONDS_TO_FINISH),
            self._outbox.drain(SECONDS_TO_FINISH),
            self._ticker.drain(SECONDS_TO_FINISH),
        )

    async def health(self) -> dict[str, Any]:
        """A snapshot for the health endpoint. Holds no customer data."""
        async with self._database.transaction() as session:
            depth, oldest = (
                await session.execute(
                    select(func.count(), func.min(InboxEvent.received_at))
                    .select_from(InboxEvent)
                    .join(Run)
                    .where(InboxEvent.status.in_(("PENDING", "WORKING")), Run.status != "ENDED")
                )
            ).one()
            actions = dict(
                (
                    await session.execute(
                        select(OutboxAction.status, func.count())
                        .join(Run)
                        .where(Run.status == "RUNNING")
                        .group_by(OutboxAction.status)
                    )
                ).all()
            )
        age = (datetime.now(UTC) - oldest).total_seconds() if oldest else 0.0
        all_running = all(s.task and not s.task.done() for s in self._states.values())
        return {
            "ok": all_running and age < STUCK_AFTER_SECONDS,
            "queue_depth": depth,
            "oldest_pending_seconds": round(age, 1),
            "actions": actions,
            "loops": {
                name: {
                    "restarts": state.restarts,
                    "last_error": state.last_error,
                    "last_error_at": state.last_error_at and state.last_error_at.isoformat(),
                }
                for name, state in self._states.items()
            },
            "last_tick_error": self._ticker.last_error,
        }

    async def _run_outbox(self) -> None:
        """Recovering is part of the loop, so a database that is still starting delays it only."""
        if not self._recovered:
            await self._outbox.recover()
            self._recovered = True
        await self._outbox.run()

    async def _keep_running(self, name: str, loop: Callable[[], Awaitable[None]]) -> None:
        """Runs a loop for ever, and starts it again a second after a crash."""
        state = self._states[name]
        while True:
            try:
                await loop()
            except Exception as error:
                state.restarts += 1
                state.last_error = safe_error(error)
                state.last_error_at = datetime.now(UTC)
                log.exception("loop crashed, starting it again", extra={"loop": name})
            await asyncio.sleep(1.0)
