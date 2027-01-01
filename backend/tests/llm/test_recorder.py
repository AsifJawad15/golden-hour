"""What is kept of a model call: cost and time, in the log and in the database."""

import json
import logging
import uuid
from decimal import Decimal

from sqlalchemy import select

from app.application.ports import CallContext
from app.infrastructure.db.tables import LlmCall
from app.infrastructure.llm.recorder import CallRecord, CallRecorder
from app.observability.logging import JsonFormatter

CALL = CallRecord("READ_MESSAGE", "gemini-3.5-flash-lite", "test-1", 840, 1_200, 90)


async def stored(db) -> list[LlmCall]:
    async with db.transaction() as session:
        return list(await session.scalars(select(LlmCall)))


async def test_a_call_is_stored_with_its_cost_and_its_run(db, run_id) -> None:
    recorder = CallRecorder(db)
    recorder.record(CALL, CallContext(run_id=run_id))
    await recorder.drain()
    (row,) = await stored(db)
    assert row.run_id == run_id and row.ok and row.latency_ms == 840
    assert row.cost_usd == Decimal("0.00058500")


async def test_a_call_whose_message_is_not_stored_yet_is_kept_without_the_link(db) -> None:
    recorder = CallRecorder(db, pauses=(0.0, 0.01))
    recorder.record(CALL, CallContext(message_id=uuid.uuid4()))
    await recorder.drain()
    (row,) = await stored(db)
    assert row.message_id is None and row.input_tokens == 1_200


async def test_every_call_is_one_log_line_with_its_cost(db, run_id, caplog) -> None:
    caplog.set_level(logging.INFO)
    recorder = CallRecorder(db)
    recorder.record(CALL, CallContext(run_id=run_id))
    await recorder.drain()
    (entry,) = [record for record in caplog.records if record.getMessage() == "llm call"]
    line = json.loads(JsonFormatter().format(entry))
    assert line["cost_usd"] == "0.000585" and line["run"] == str(run_id)
    shown = {"purpose", "model", "input_tokens", "output_tokens", "latency_ms", "ok", "case"}
    assert shown <= line.keys()
