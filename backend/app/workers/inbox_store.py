"""Stores every event the city sends, exactly once, in the right run.

Two things make this harder than an insert:

- The same event can come twice: the city repeats it until it gets a 200, and we read
  the whole inbox again when catching up. Same run, number and content = a repeat.
- The city reuses names. After it restarts, the next run is R-1 again. Same name and
  number with *other* content = a new run, which gets its own row and id. The first event
  of a run carries a bank's token, and tokens are never the same in two runs.

Both the event endpoint and catching up go through here, so they cannot disagree.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import InboxEvent, Run
from app.observability.redaction import mask_json

CONNECTION_CHECK = "CONNECTION_CHECK"


class InvalidEvent(ValueError):
    """Not an event of the city: one of the fields every event has is missing."""


@dataclass(frozen=True, slots=True)
class Stored:
    """Where an event went."""

    run_id: uuid.UUID
    n: int
    is_new: bool  # False = we already had it


class InboxStore:
    """Writes events to the table. Knows nothing about what they mean."""

    def __init__(self, database: Database, city_url: str) -> None:
        """`city_url` is part of a run's identity: two cities can both have an R-1."""
        self._database = database
        self._city_url = city_url

    async def store(self, payload: dict[str, Any]) -> Stored:
        """Stores one event. When this returns, it is safe on disk."""
        return (await self.store_all([payload]))[0]

    async def store_all(self, payloads: list[dict[str, Any]]) -> list[Stored]:
        """Stores events of one or more runs in one transaction, in the order given."""
        for payload in payloads:
            _check(payload)
        async with self._database.transaction() as session:
            return [await self._store(session, payload) for payload in payloads]

    async def _store(self, session: AsyncSession, payload: dict[str, Any]) -> Stored:
        """Decides: a repeat, the next event of a run we know, or the first of a new run."""
        city_run_id, n = payload["run_id"], payload["n"]
        # Two first events of a run can arrive at the same moment. Without this lock both
        # would see "no such run" and create one each.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"),
            {"name": f"{self._city_url}|{city_run_id}"},
        )
        content = content_hash(payload)
        run = await self._latest_run(session, city_run_id)
        if run is not None:
            known = await session.scalar(
                select(InboxEvent.payload_hash).where(
                    InboxEvent.run_id == run.id, InboxEvent.n == n
                )
            )
            if known == content:
                return Stored(run.id, n, is_new=False)
            if known is not None or _joins_after_start(run, payload):
                run = None
        if run is None:
            run = await self._start_run(session, city_run_id)
        await session.execute(
            insert(InboxEvent).values(
                run_id=run.id,
                n=n,
                kind=payload["kind"],
                payload=mask_json(payload),
                payload_hash=content,
                # Our own clock, not the database's: the city clock is derived from this.
                received_at=datetime.now(UTC),
            )
        )
        return Stored(run.id, n, is_new=True)

    async def _latest_run(self, session: AsyncSession, city_run_id: str) -> Run | None:
        """The newest run with this name, the only one that can still get events."""
        return await session.scalar(
            select(Run)
            .where(Run.city_url == self._city_url, Run.city_run_id == city_run_id)
            .order_by(Run.created_at.desc())
            .limit(1)
        )

    async def _start_run(self, session: AsyncSession, city_run_id: str) -> Run:
        """A new row. An older run with this name is over, whether or not we heard its end."""
        await session.execute(
            update(Run)
            .where(Run.city_url == self._city_url, Run.city_run_id == city_run_id)
            .values(status="ENDED")
        )
        # clock_timestamp() moves within a transaction; now() would tie when two runs start in one.
        run = Run(
            city_url=self._city_url, city_run_id=city_run_id, created_at=func.clock_timestamp()
        )
        session.add(run)
        await session.flush()
        return run


def content_hash(payload: dict[str, Any]) -> str:
    """The same content gives the same hash, whatever the order of its fields."""
    return hashlib.sha256(json.dumps(_plain(payload), sort_keys=True).encode()).hexdigest()


def _plain(value: Any) -> Any:
    """1.0 and 1 are the same number, but not the same text."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _joins_after_start(run: Run, payload: dict[str, Any]) -> bool:
    """Banks only join before the clock starts, so this one belongs to the next run."""
    return payload["kind"] == "BANK_JOINED" and run.status != "JOINING"


def _check(payload: dict[str, Any]) -> None:
    """Raises InvalidEvent unless the fields that we file events by are there."""
    n = payload.get("n")
    has_names = all(
        isinstance(payload.get(field), str) and payload[field] for field in ("run_id", "kind")
    )
    if not has_names or not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise InvalidEvent("an event needs run_id, n and kind")
