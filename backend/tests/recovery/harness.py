"""Puts the workers, a real Postgres and the fake city together for a test.

Uses its own databases, `golden_city_test` and two spares, created on first use. The tables
are emptied before each test, so tests do not depend on each other.
"""

import asyncio
import os
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress
from typing import Any

import asyncpg
import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.infrastructure.city.client import CityClient
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import Base, Case, InboxEvent, OutboxAction, Run
from app.workers.inbox_store import InboxStore
from app.workers.supervisor import Supervisor
from tests.support.fake_city import KEY, STARTS_AT, FakeCity, FakeRun

# Not "localhost": Windows tries IPv6 first, and every new connection then takes two seconds.
SERVER = os.environ.get("TEST_DATABASE_SERVER", "golden:golden@127.0.0.1:5440")
DATABASES = ("golden_city_test", "golden_city_test_2", "golden_city_test_3")
CITY_URL = "http://city.test"


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def shared_database() -> AsyncIterator[Database]:
    """A database only this test process uses, with fresh tables and one set of connections.

    Several people run tests at once, and two runs in one database empty each other's
    tables. The lock is held until this process ends, even if it is killed.
    """
    server = await asyncpg.connect(f"postgresql://{SERVER}/postgres")
    for name in DATABASES:
        if await server.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", name):
            break
    else:
        pytest.fail(f"all test databases are in use: {', '.join(DATABASES)}")
    with suppress(asyncpg.DuplicateDatabaseError):
        await server.execute(f"CREATE DATABASE {name}")
    # Nobody needs this data after a power cut, and waiting for the disk is most of the time.
    await server.execute(f"ALTER DATABASE {name} SET synchronous_commit = off")
    database = Database(f"postgresql+asyncpg://{SERVER}/{name}")
    async with database.engine.begin() as setup:
        await setup.run_sync(Base.metadata.drop_all)
        await setup.run_sync(Base.metadata.create_all)
    yield database
    await database.close()
    await server.close()


class RecordingHandler:
    """Stands in for the workflow: remembers what it was told, and can be made to fail."""

    def __init__(self) -> None:
        """Takes everything without complaint until a test says otherwise."""
        self.events: list[tuple[str, int]] = []
        self.ticks = 0
        self.changed: list[uuid.UUID] = []
        self.failures: dict[int, int] = {}  # event number -> how often to fail on it
        self.slow: dict[int, float] = {}  # event number -> seconds of work

    async def handle(self, run: Run, event: InboxEvent) -> None:
        """Takes its time or fails first, if the test asked for that."""
        await asyncio.sleep(self.slow.get(event.n, 0))
        if self.failures.get(event.n, 0) > 0:
            self.failures[event.n] -= 1
            raise RuntimeError("the model is tired")
        self.events.append((event.kind, event.n))

    async def tick(self, run: Run) -> None:
        """Counts the turns."""
        self.ticks += 1

    async def on_action_changed(self, action_id: uuid.UUID) -> None:
        """Remembers which actions we were told about."""
        self.changed.append(action_id)


class World:
    """The fake city, our database and, between `start` and `stop`, our running service."""

    def __init__(self, database: Database) -> None:
        """Connects our client to the fake city. Nothing runs yet."""
        self.database = database
        self.city = FakeCity()
        self.client = CityClient(
            CITY_URL, KEY, "salt", transport=httpx.ASGITransport(self.city.app)
        )
        self.store = InboxStore(database, CITY_URL)
        self.handler = RecordingHandler()
        self.supervisor: Supervisor | None = None
        self._posting: asyncio.Task[None] | None = None
        self._delivered: set[tuple[int, int]] = set()

    async def start(self) -> None:
        """Our service starts, as a new process would."""
        self.supervisor = Supervisor(
            self.database,
            self.client,
            self.handler,
            self.handler.on_action_changed,
            city_url=CITY_URL,
        )
        await self.supervisor.start()

    async def stop(self) -> None:
        """Our service shuts down in an orderly way."""
        if self.supervisor:
            await self.supervisor.stop()
            self.supervisor = None

    async def crash(self) -> None:
        """Dies without finishing anything, unlike `stop`."""
        assert self.supervisor is not None
        supervisor, self.supervisor = self.supervisor, None
        for pool in (supervisor._inbox._tasks, supervisor._outbox._jobs):
            await pool.drain(0)
        await supervisor.stop()

    def deliver_events(self, run: FakeRun) -> None:
        """Plays the city's side from now on: sends each new event once, and finishes actions."""
        self._posting = asyncio.create_task(self._deliver(run))

    async def _deliver(self, run: FakeRun) -> None:
        """The loop behind `deliver_events`."""
        while True:
            self.city.finish_actions(run)
            for event in list(run.events):
                if (id(run), event["n"]) not in self._delivered:
                    self._delivered.add((id(run), event["n"]))
                    await self.store.store(event)
                    if self.supervisor:
                        self.supervisor.wake_inbox()
            await asyncio.sleep(0.02)

    async def close(self) -> None:
        """Stops both sides after a test."""
        if self._posting:
            self._posting.cancel()
            with suppress(asyncio.CancelledError):
                await self._posting
        if self.supervisor:
            await self.crash()  # tests make handlers slow on purpose; nobody waits for those
        await self.client.close()

    # --- Shortcuts -----------------------------------------------------------------------

    async def running(self, run_id: str = "R-1") -> FakeRun:
        """Our service is up, all banks are connected and the clock runs."""
        run = self.city.start_run(run_id)
        await self.start()
        self.deliver_events(run)
        await self.until(lambda: self.count(Run, Run.status == "RUNNING"))
        return run

    async def open_case(self, run: FakeRun, message_id: str = "MSG-1") -> Case:
        """A case that exists at the city and in our database."""
        city_case_id = await self.client.open_case(run.run_id, [message_id])
        async with self.database.transaction() as session:
            ours = await session.scalar(select(Run).order_by(Run.created_at.desc()).limit(1))
            case = Case(
                run_id=ours.id, city_case_id=city_case_id, kind="THEFT", opened_at=STARTS_AT
            )
            session.add(case)
        return case

    async def decide(self, case: Case, kind: str, key: str, **params: Any) -> uuid.UUID:
        """What the workflow does when it wants something from the city."""
        async with self.database.transaction() as session:
            action = OutboxAction(
                run_id=case.run_id, case_id=case.id, type=kind, params=params, idempotency_key=key
            )
            session.add(action)
        return action.id

    async def request_freeze(self, case: Case, account: str = "NB-9", key: str = "f") -> uuid.UUID:
        """The decision that matters most in these tests: freeze 500 Taka."""
        return await self.decide(
            case, "REQUEST_FREEZE", key, account_id=account, amount=500, basis="DOC", evidence=[]
        )

    async def action(self, action_id: uuid.UUID) -> OutboxAction:
        """Our row of an action, as it is now."""
        async with self.database.transaction() as session:
            return await session.get_one(OutboxAction, action_id)

    async def until_action(self, action_id: uuid.UUID, status: str) -> OutboxAction:
        """Waits for a status and returns the row."""

        async def reached() -> bool:
            """Does the row have the status yet?"""
            return (await self.action(action_id)).status == status

        await self.until(reached)
        return await self.action(action_id)

    async def count(self, table: Any, *conditions: Any) -> int:
        """How many rows of a table meet the conditions."""
        async with self.database.transaction() as session:
            return len((await session.scalars(select(table).where(*conditions))).all())

    async def is_handling(self, n: int) -> bool:
        """Is event `n` being handled right now, and is everything before it finished?

        Waiting for any WORKING event is not enough: it may be the start of the run.
        """
        before = await self.count(InboxEvent, InboxEvent.n < n, InboxEvent.status != "DONE")
        return not before and bool(
            await self.count(InboxEvent, InboxEvent.n == n, InboxEvent.status == "WORKING")
        )

    async def events(self, *conditions: Any) -> list[InboxEvent]:
        """Stored events that meet the conditions, in the order they came."""
        async with self.database.transaction() as session:
            found = await session.scalars(
                select(InboxEvent).where(*conditions).order_by(InboxEvent.id)
            )
            return list(found.all())

    # Long, because a busy laptop can be ten times slower. A test that passes never waits for it.
    async def until(self, condition: Callable[[], Awaitable[Any]], seconds: float = 30) -> None:
        """Returns as soon as the condition holds, and fails when it never does."""
        deadline = time.monotonic() + seconds
        while not await condition():
            if time.monotonic() > deadline:
                raise AssertionError("it did not happen in time")
            await asyncio.sleep(0.03)


@pytest_asyncio.fixture(loop_scope="session")
async def world(shared_database: Database) -> AsyncIterator[World]:
    """A fresh world for each test, with empty tables."""
    async with shared_database.transaction() as session:
        # For a handful of rows, DELETE is a hundred times faster than TRUNCATE.
        for table in reversed(Base.metadata.sorted_tables):
            await session.execute(table.delete())
    world = World(shared_database)
    yield world
    await world.close()
