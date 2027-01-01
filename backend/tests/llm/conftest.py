"""A database of its own for the library tests, so they never touch anybody else's rows.

They need the development database server: `docker compose up -d db`. Without it they are
skipped, and the unit tests still cover the reading and the checks.
"""

import uuid
from collections.abc import AsyncIterator

import asyncpg
import pytest
from sqlalchemy import text

from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import Base, Run, User

SERVER = "postgresql://golden:golden@127.0.0.1:5440"  # not "localhost": that tries IPv6 first, 2 s
NAME = "golden_docs_test"


_schema_is_ready = False


@pytest.fixture
async def db() -> AsyncIterator[Database]:
    """The test database without runs, users or notices. Loaded library rows may stay.

    Emptying only what a test can fill is a hundred times faster than truncating every table.
    """
    global _schema_is_ready
    await _create_database()
    url = f"{SERVER}/{NAME}".replace("postgresql://", "postgresql+asyncpg://")
    database = Database(url)
    async with database.engine.begin() as connection:
        if not _schema_is_ready:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
            _schema_is_ready = True
        for statement in (
            "DELETE FROM llm_calls",
            "DELETE FROM document_withdrawals",
            "DELETE FROM bank_documents WHERE run_id IS NOT NULL",
            "DELETE FROM notices",
            "DELETE FROM runs",
            "DELETE FROM users",
        ):
            await connection.execute(text(statement))
    yield database
    await database.close()


@pytest.fixture
async def run_id(db: Database) -> uuid.UUID:
    """A run to hang rule changes on."""
    async with db.transaction() as session:
        run = Run(city_url="http://city.test", city_run_id="R-1")
        session.add(run)
        await session.flush()
        return run.id


@pytest.fixture
async def officer_id(db: Database) -> uuid.UUID:
    """Somebody who can write a notice."""
    async with db.transaction() as session:
        user = User(email="o@bank.test", name="Officer", password_hash="-", role="OFFICER")
        session.add(user)
        await session.flush()
        return user.id


async def _create_database() -> None:
    """Creates the test database on first use."""
    try:
        connection = await asyncpg.connect(f"{SERVER}/postgres", timeout=3)
    except (OSError, TimeoutError):
        pytest.skip("the database server on port 5440 is not running")
    try:
        if not await connection.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", NAME):
            await connection.execute(f"CREATE DATABASE {NAME}")
    finally:
        await connection.close()
