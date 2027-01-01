"""A running portal with the sample cases, shared by all portal tests, and its own checks.

Each test module starts the app once (`running_portal`) and gives every test its own view of
the sample data (`fresh_world`). Sessions are written straight into the database, so that
only the sign-in tests pay for slow password hashing.
"""

import asyncio
import os
import secrets
import uuid
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.dependencies import SESSION_COOKIE, session_hash
from app.api.passwords import hash_password
from app.api.throttle import LoginThrottle
from app.config import Settings
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import BankTenant, User, UserSession
from app.seed import seed_first_users
from scripts.dev_portal import create_dev_app
from tests.support.sample_data import SampleData, insert_sample_data, prepare_database

# 127.0.0.1 and not "localhost": Windows tries IPv6 first and loses 2 seconds per connection.
DATABASE_URL = os.environ.get(
    "PORTAL_TEST_DATABASE_URL",
    "postgresql+asyncpg://golden:golden@127.0.0.1:5440/golden_portal_test",
)
PASSWORD = secrets.token_urlsafe(12)  # a new one for every test session

# Who takes part. The last three each fail for a different reason.
PEOPLE = {
    "admin": ("ADMIN", None, "APPROVED"),
    "BCB": ("OFFICER", "BCB", "APPROVED"),
    "NEON": ("OFFICER", "NEON", "APPROVED"),
    "DOEL": ("OFFICER", "DOEL", "APPROVED"),
    "waiting": ("OFFICER", "BCB", "PENDING"),
    "suspended": ("OFFICER", "BCB", "SUSPENDED"),
    "bank waiting": ("OFFICER", "SKY", "APPROVED"),
}


@dataclass
class World:
    """The running app, its database, and the ids of everything in it."""

    app: FastAPI
    db: Database
    data: SampleData
    users: dict[str, uuid.UUID]

    @asynccontextmanager
    async def browser(self, who: str | None = None) -> AsyncIterator[AsyncClient]:
        """A browser, signed in as `who`."""
        transport = ASGITransport(app=self.app, raise_app_exceptions=False)
        headers = {"Content-Type": "application/json"}
        async with AsyncClient(
            transport=transport, base_url="http://portal.test", headers=headers
        ) as client:
            if who:
                client.cookies.set(SESSION_COOKIE, await self.start_session(who))
            yield client

    async def start_session(self, who: str, lasts: timedelta = timedelta(hours=1)) -> str:
        """Sign somebody in without a password, and return the cookie's value."""
        token = secrets.token_urlsafe(32)
        async with self.db.transaction() as session:
            session.add(
                UserSession(
                    token_hash=session_hash(token),
                    user_id=self.users[who],
                    expires_at=datetime.now(UTC) + lasts,
                )
            )
        return token

    async def get(self, who: str, path: str) -> Any:
        """The JSON that `who` gets from a path that must work for them."""
        async with self.browser(who) as browser:
            answer = await browser.get(path)
        assert answer.status_code == 200, answer.text
        return answer.json()


def email_of(who: str) -> str:
    """The email address of one of the people above."""
    return f"{who.replace(' ', '.').lower()}@people.example"


@asynccontextmanager
async def running_portal() -> AsyncIterator[FastAPI]:
    """The app on top of the sample data. One per test module, because starting it is slow."""
    _sample_data_once()
    app = create_dev_app(Settings(_env_file=None, database_url=DATABASE_URL))
    app.state.db = UndoneDatabase(DATABASE_URL)
    yield app
    await app.state.db.close()


@asynccontextmanager
async def fresh_world(app: FastAPI) -> AsyncIterator[World]:
    """What one test works with. Whatever it changes is undone after it."""
    data, users = _sample_data_once()
    db, settings = app.state.db, app.state.settings
    app.state.login_throttle = LoginThrottle()
    async with db.undo_everything():
        yield World(app, db, data, users)
    app.state.db, app.state.settings = db, settings


class UndoneDatabase(Database):
    """Runs every transaction of the app inside one that never commits.

    That gives each test its own untouched sample data without inserting it again.
    """

    @asynccontextmanager
    async def undo_everything(self) -> AsyncIterator[None]:
        """Open the surrounding transaction, and roll it back at the end."""
        async with self.engine.connect() as connection:
            outer = await connection.begin()
            self._sessions = async_sessionmaker(
                connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
            )
            yield
            await outer.rollback()


@cache
def _sample_data_once() -> tuple[SampleData, dict[str, uuid.UUID]]:
    """Insert once per test run. In a thread, because tests already run in an event loop."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(_insert_sample_data())).result()


async def _insert_sample_data() -> tuple[SampleData, dict[str, uuid.UUID]]:
    """Build the tables, the people and the cases."""
    await prepare_database(DATABASE_URL, reset=True)
    db = Database(DATABASE_URL)
    await seed_first_users(db, Settings(_env_file=None))
    users = await _add_people(db)
    data = await insert_sample_data(db)
    await db.close()
    return data, users


async def _add_people(db: Database) -> dict[str, uuid.UUID]:
    """Add one user of every kind. They share a password, so it is hashed only once."""
    password_hash = await hash_password(PASSWORD)
    users = {
        who: User(
            id=uuid.uuid4(),
            email=email_of(who),
            name=f"Officer {who}",
            password_hash=password_hash,
            role=role,
            bank=bank,
            status=status,
        )
        for who, (role, bank, status) in PEOPLE.items()
    }
    async with db.transaction() as session:
        await session.execute(
            update(BankTenant)
            .where(BankTenant.bank.in_(("BCB", "NEON", "DOEL")))
            .values(status="APPROVED")
        )
        session.add_all(users.values())
    return {who: user.id for who, user in users.items()}


# --- Checks of the sample data and the server around the API ------------------------------


pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def portal() -> AsyncIterator[FastAPI]:
    """The running app, shared by the tests in this file."""
    async with running_portal() as app:
        yield app


@pytest_asyncio.fixture(loop_scope="module")
async def world(portal: FastAPI) -> AsyncIterator[World]:
    """Untouched sample data for each test."""
    async with fresh_world(portal) as fresh:
        yield fresh


async def test_sample_data_never_goes_into_a_real_database() -> None:
    """The name is checked before anything connects, so a typing mistake does no harm."""
    with pytest.raises(SystemExit):
        await prepare_database("postgresql+asyncpg://nobody@localhost:1/golden", reset=True)


async def test_every_answer_carries_the_security_headers(world: World) -> None:
    """Also on errors, where a framework easily forgets them."""
    async with world.browser() as browser:
        for path in ("/health", "/api/auth/me", "/api/nowhere"):
            headers = (await browser.get(path)).headers
            assert "script-src 'self'" in headers["content-security-policy"]
            assert "frame-ancestors 'none'" in headers["content-security-policy"]
            assert headers["x-frame-options"] == "DENY"
            assert headers["x-content-type-options"] == "nosniff"
            assert headers["referrer-policy"] == "same-origin"


async def test_errors_have_one_shape_and_no_details(world: World) -> None:
    """One example of every way in which a request can be wrong."""
    async with world.browser("BCB") as browser:
        answers = [
            await browser.get("/api/nowhere"),
            await browser.delete("/api/portal/overview"),
            await browser.get("/api/portal/cases/not-a-case"),
            await browser.get("/api/portal/cases?cursor=nonsense"),
            await browser.get("/api/portal/search?q=%00"),
            await browser.post("/api/portal/notices", content="{broken"),
            await browser.post("/api/portal/notices", json={"title": "x" * 70_000, "body": "x"}),
        ]
    assert [a.status_code for a in answers] == [404, 405, 422, 400, 422, 422, 413]
    for answer in answers:
        assert set(answer.json()) == {"error", "message"}


async def test_an_unexpected_error_never_shows_what_happened(world: World) -> None:
    """A bug must not tell a stranger how we are built."""
    world.app.state.db = None
    async with world.browser() as browser:
        browser.cookies.set(SESSION_COOKIE, "any")
        answer = await browser.get("/api/auth/me")
    assert answer.status_code == 500
    assert answer.json()["error"] == "INTERNAL_ERROR"
    assert "NoneType" not in answer.text


async def test_seeded_banks_all_exist(world: World) -> None:
    """All five banks have a tenant, also those that never signed up."""
    async with world.db.transaction() as session:
        banks = set(await session.scalars(select(BankTenant.bank)))
    assert banks == {"BCB", "DOEL", "NEON", "OHB", "SKY"}
