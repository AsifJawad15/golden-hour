"""The workflow's front door: every event of a run comes here.

Handling is safe to repeat. An event only says "look again"; what to do follows from the
facts at that moment, so duplicates, late events and restarts need no special cases.
"""

import asyncio
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import cast, select, update
from sqlalchemy.dialects.postgresql import JSONB

from app.application.case_desk import CaseDesk, CaseFile
from app.application.identity_case import IdentityCase
from app.application.intake import Intake
from app.application.release_case import ReleaseCase
from app.application.results import take_answer
from app.application.rule_change import take_in_rule_change
from app.application.theft_case import TheftCase
from app.domain.models import CallerInfo
from app.infrastructure.db.tables import Case, FreezeRecord, InboxEvent, Message, OutboxAction, Run

log = logging.getLogger(__name__)
WRAP_UP = timedelta(minutes=3)  # from here on every open case is looked at until it is closed
LOOKS_AT_ONCE = 4


class EventHandler:
    """Sends each event to the case it concerns and lets that case look again."""

    def __init__(self, desk: CaseDesk) -> None:
        self.desk = desk
        self.intake = Intake(desk)
        self.workflows = {
            "THEFT": TheftCase(desk),
            "RELEASE": ReleaseCase(desk),
            "OTHER": IdentityCase(desk),
        }
        self._queued: set[uuid.UUID] = set()
        self._looks = asyncio.Semaphore(LOOKS_AT_ONCE)

    async def handle(self, run: Run, event: InboxEvent) -> None:
        """Take one event from the inbox. Called again after a failure, so it must be repeatable."""
        payload = event.payload
        match event.kind:
            case "MESSAGE":
                await self._look(run, await self.intake.receive(run, payload))
            case "ACTION_RESULT" | "TRANSFER_SEEN":
                await self._look(run, await self._case_of_action(run, payload["action_id"]))
            case "CALLER_UPDATE":
                await self._caller_update(run, payload)
            case "FREEZE_LAPSED":
                await self._freeze_lapsed(run, payload)
            case "RULE_CHANGE":
                await take_in_rule_change(self.desk, run, payload)
                await self._look_at_all(run)
            case "RUN_ENDED":
                await self._look_at_all(run)
                self.desk.forget(run)

    async def tick(self, run: Run) -> None:
        """Look at cases nobody has looked at for a while, and wrap up before the end."""
        now = self.desk.city_now(run)
        ending = bool(run.ends_at and now >= run.ends_at - WRAP_UP)
        async with self.desk.db.transaction() as session:
            rows = await session.execute(
                select(Case.id, Case.state).where(Case.run_id == run.id, Case.status == "OPEN")
            )
            due = [case_id for case_id, state in rows if ending or _is_due(state, now)]
        await self._look_many(run, due)

    async def action_changed(self, action_id: uuid.UUID) -> None:
        """An action failed, or a bank did not answer. Let the case react."""
        async with self.desk.db.transaction() as session:
            action = await session.get_one(OutboxAction, action_id)
            run = await session.get_one(Run, action.run_id)
        await self._look(run, action.case_id)

    # --- Looking ------------------------------------------------------------------------

    async def _look(self, run: Run, case_id: uuid.UUID | None) -> None:
        """Let one case look at its facts. Waiting looks at the same case are merged into one."""
        if case_id is None or case_id in self._queued:
            return  # a look that hasn't started yet will see the newest facts anyway
        self._queued.add(case_id)
        try:
            async with self._looks:
                entered = lambda: self._queued.discard(case_id)  # noqa: E731
                async with self.desk.open(run, case_id, entered) as file:
                    await self.workflows[file.case.kind].look(file)
        finally:
            self._queued.discard(case_id)

    async def _look_many(self, run: Run, case_ids: list[uuid.UUID]) -> None:
        """Look at several cases side by side. One that fails doesn't stop the others."""
        results = await asyncio.gather(
            *(self._look(run, case_id) for case_id in case_ids), return_exceptions=True
        )
        for case_id, result in zip(case_ids, results, strict=True):
            if isinstance(result, BaseException):  # one broken case must not stop the others
                log.error("look failed", extra={"case": str(case_id)}, exc_info=result)

    async def _look_at_all(self, run: Run) -> None:
        """Look at every open case of the run, for news that may concern any of them."""
        async with self.desk.db.transaction() as session:
            open_cases = list(
                await session.scalars(
                    select(Case.id).where(Case.run_id == run.id, Case.status == "OPEN")
                )
            )
        await self._look_many(run, open_cases)

    # --- Finding the case an event is about -------------------------------------------------

    async def _case_of_action(self, run: Run, city_action_id: str) -> uuid.UUID | None:
        """Which case started this action?"""
        async with self.desk.db.transaction() as session:
            return await session.scalar(
                select(OutboxAction.case_id).where(
                    OutboxAction.run_id == run.id, OutboxAction.city_action_id == city_action_id
                )
            )

    async def _caller_update(self, run: Run, payload: dict[str, Any]) -> None:
        """A caller sent something later than we asked for it. Store it and look again."""
        async with self.desk.db.transaction() as session:
            case_id = await session.scalar(
                select(Message.case_id).where(
                    Message.run_id == run.id, Message.city_message_id == payload["message_id"]
                )
            )
        if case_id is None:
            return
        async with self.desk.open(run, case_id) as file:
            info = CallerInfo(payload["info"])
            await take_answer(self.desk, file, info, payload["message_id"], payload)
        await self._look(run, case_id)

    async def _learn_real_life(self, file: CaseFile, freeze: FreezeRecord, ended: datetime) -> None:
        """Believe the bank's system over its paper when a freeze ends earlier than written."""
        planned = int(file.state.noted.get(f"life:{freeze.freeze_id}", 0))
        if not freeze.expires_at or not planned or not freeze.basis:
            return
        real = planned - _minutes(freeze.expires_at - ended)
        if 0 < real < planned:
            learned = {freeze.basis: real}
            file.real_minutes |= learned
            await file.session.execute(
                update(Run)
                .where(Run.id == file.run.id)
                # Adds to what other cases learned, instead of replacing it.
                .values(real_minutes=Run.real_minutes.op("||")(cast(learned, JSONB)))
                .execution_options(synchronize_session=False)
            )
            file.note(
                "RULE",
                f"{freeze.bank}'s temporary freezes really last {real} minutes",
                reason=f"{freeze.basis} says {planned} minutes, but the bank's system ended this "
                "one earlier. We believe the system and renew sooner from now on.",
                bank=freeze.bank,
                documents=[freeze.basis],
            )

    async def _freeze_lapsed(self, run: Run, payload: dict[str, Any]) -> None:
        """A temporary freeze ended because nobody confirmed it. Record that and look again."""
        async with self.desk.db.transaction() as session:
            freeze = await session.get(FreezeRecord, (run.id, payload["freeze_id"]))
            if freeze is None:
                return
            case_id = freeze.case_id
        async with self.desk.open(run, case_id) as file:
            mine = next(f for f in file.freezes if f.freeze_id == payload["freeze_id"])
            if mine.status != "LAPSED":
                mine.status = "LAPSED"
                await self._learn_real_life(file, mine, datetime.fromisoformat(payload["at"]))
                file.note(
                    "RESULT",
                    f"The temporary freeze on {mine.account_id} ended",
                    reason="Nobody confirmed it in time, because the bank's proof was missing.",
                    status="FAILED",
                    bank=mine.bank,
                    documents=[mine.basis] if mine.basis else [],
                )
        await self._look(run, case_id)


def _minutes(span: timedelta) -> int:
    """Whole minutes in a span of time, rounded to the nearest."""
    return round(span.total_seconds() / 60)


def _is_due(state: dict[str, Any], now: datetime) -> bool:
    """Is it time for this case's regular look?"""
    at = (state or {}).get("next_check_at")
    return at is None or now >= datetime.fromisoformat(at)
