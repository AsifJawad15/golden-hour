"""Writes one row per model call: tokens, time and cost, and never what was said.

It runs in the background. The workflow may hold a lock on the very case the row points
to, or may not have committed the message yet, and then writing here would wait for the
workflow while the workflow waits for the model. So a row that cannot be linked is tried
again a little later, and in the end stored without its links rather than lost.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.application.ports import CallContext
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import LlmCall
from app.infrastructure.llm.pricing import cost_usd
from app.observability.redaction import safe_error

log = logging.getLogger(__name__)

PAUSES_BEFORE_A_LINKED_TRY = (0.0, 2.0, 8.0)


@dataclass(frozen=True, slots=True)
class CallRecord:
    """What we note about one attempt, whether it worked or not."""

    purpose: str
    model: str
    prompt_version: str
    latency_ms: int
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None  # one of our short codes; None = the answer was used

    @property
    def cost_usd(self) -> Decimal:
        """What the call would cost at list price."""
        return cost_usd(self.model, self.input_tokens, self.output_tokens)


class Recorder(Protocol):
    """Where the router reports its calls."""

    def record(self, call: CallRecord, ctx: CallContext) -> None:
        """Must return at once and must never raise."""
        ...


class MemoryRecorder:
    """Keeps the calls in a list. For scripts and tests, which have no database."""

    def __init__(self) -> None:
        """Starts with an empty list."""
        self.calls: list[CallRecord] = []

    def record(self, call: CallRecord, ctx: CallContext) -> None:
        """Remembers the call."""
        self.calls.append(call)

    @property
    def total_usd(self) -> Decimal:
        """The list price of all calls so far."""
        return sum((call.cost_usd for call in self.calls), Decimal(0))


class CallRecorder:
    """Logs every call with its cost, and stores it in `llm_calls` in the background."""

    def __init__(
        self, db: Database, pauses: tuple[float, ...] = PAUSES_BEFORE_A_LINKED_TRY
    ) -> None:
        """`pauses` are the waits before each try that keeps the links."""
        self._db = db
        self._pauses = pauses
        self._writing: set[asyncio.Task[None]] = set()

    def record(self, call: CallRecord, ctx: CallContext) -> None:
        """Logs the call now and starts writing its row. Returns at once."""
        _log_call(call, ctx)
        task = asyncio.create_task(self._write(call, ctx))
        self._writing.add(task)  # without this reference the task could be collected
        task.add_done_callback(self._writing.discard)

    async def drain(self) -> None:
        """Waits for the rows still being written. Call when shutting down."""
        await asyncio.gather(*self._writing)

    async def _write(self, call: CallRecord, ctx: CallContext) -> None:
        """Tries with the links to run, case and message first, and at last without them."""
        for pause in self._pauses:
            await asyncio.sleep(pause)
            if await self._try(call, ctx):
                return
        if not await self._try(call, CallContext()):
            log.warning("model call not stored", extra={"purpose": call.purpose})

    async def _try(self, call: CallRecord, ctx: CallContext) -> bool:
        """One attempt to insert the row. False when the database refuses or is busy."""
        try:
            async with self._db.transaction() as session:
                await session.execute(text("SET LOCAL lock_timeout = '2s'"))
                session.add(_row(call, ctx))
        except (SQLAlchemyError, OSError) as error:
            log.debug("model call not stored yet", extra={"reason": safe_error(error)})
            return False
        return True


def _log_call(call: CallRecord, ctx: CallContext) -> None:
    """One line per call, so the cost can be followed live. Holds ids and numbers only."""
    log.info(
        "llm call",
        extra={
            "purpose": call.purpose,
            "model": call.model,
            "input_tokens": call.input_tokens,
            "output_tokens": call.output_tokens,
            "cost_usd": f"{call.cost_usd:f}",  # plain decimals, never 1E-5
            "latency_ms": call.latency_ms,
            "ok": call.error is None,
            "reason": call.error,
            "run": _id(ctx.run_id),
            "case": _id(ctx.case_id),
            "message_id": _id(ctx.message_id),
        },
    )


def _id(value: uuid.UUID | None) -> str | None:
    """An id as text, or nothing when the call belongs to no run, case or message."""
    return str(value) if value else None


def _row(call: CallRecord, ctx: CallContext) -> LlmCall:
    """The database row of one call."""
    return LlmCall(
        run_id=ctx.run_id,
        case_id=ctx.case_id,
        message_id=ctx.message_id,
        purpose=call.purpose,
        model=call.model,
        prompt_version=call.prompt_version,
        input_tokens=call.input_tokens,
        output_tokens=call.output_tokens,
        cost_usd=call.cost_usd,
        latency_ms=call.latency_ms,
        ok=call.error is None,
        error=call.error,
    )
