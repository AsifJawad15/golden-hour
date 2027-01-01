"""One look at one case: load everything, let a workflow think, save it all at once.

A look is a single database transaction. If anything fails, or the process dies, nothing
of it remains and the event that caused it is simply handled again. Actions are written
to the outbox in the same transaction, so a decision and its action can't drift apart.
"""

import asyncio
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.bank_records import BankRecords
from app.application.codec import claim_from_json, evidence_item
from app.application.ports import CallContext, City, Reader, RuleLibrary
from app.application.state import CaseState
from app.domain.models import Claim, EvidenceItem, EvidenceKind
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import (
    Case,
    CaseBank,
    CaseStep,
    Evidence,
    FreezeRecord,
    Message,
    OutboxAction,
    Run,
)

LIVE = ("QUEUED", "STARTED", "UNKNOWN")  # an action whose result we still expect
HOLDING = ("STARTING", "ACTIVE", "UNDER_REVIEW")  # a freeze that holds money right now


@dataclass(slots=True)
class CaseFile:
    """Everything known about a case during one look, and the pen to write its record."""

    session: AsyncSession
    run: Run
    case: Case
    state: CaseState
    records: BankRecords
    now: datetime  # city time
    messages: list[Message]
    evidence: list[Evidence]
    actions: list[OutboxAction]
    freezes: list[FreezeRecord]
    real_minutes: dict[str, int]  # see Run.real_minutes

    # --- Reading ------------------------------------------------------------------

    @property
    def closed(self) -> bool:
        """True once the case is closed. A closed case accepts nothing more from the city."""
        return self.case.status == "CLOSED"

    def claims(self) -> list[tuple[Message, Claim]]:
        """Every message of the case with what we understood from it."""
        return [(m, claim_from_json(m.claim)) for m in self.messages if m.claim]

    def context(self, urgent: bool = False) -> CallContext:
        """Tells a model call which case pays for it, and whether it is urgent."""
        return CallContext(run_id=self.run.id, case_id=self.case.id, urgent=urgent)

    def actions_of(self, kind: str, **params: Any) -> list[OutboxAction]:
        """All actions of one type, optionally only those with these parameters."""
        return [
            a
            for a in self.actions
            if a.type == kind and all(a.params.get(k) == v for k, v in params.items())
        ]

    def live(self, kind: str, **params: Any) -> list[OutboxAction]:
        """Actions of one type whose result we still wait for."""
        return [a for a in self.actions_of(kind, **params) if a.status in LIVE]

    def holding(self, account_id: str | None = None) -> list[FreezeRecord]:
        """Freezes that hold money right now, in one account or in the whole case."""
        return [
            f
            for f in self.freezes
            if f.status in HOLDING and (account_id is None or f.account_id == account_id)
        ]

    def evidence_items(self) -> list[EvidenceItem]:
        """Evidence we may send. A police report counts only if it matched the records."""
        return [
            evidence_item(e)
            for e in self.evidence
            if e.kind != EvidenceKind.FILE
            or e.info != "POLICE_REPORT"
            or e.evidence_id in self.state.report_file_ok
        ]

    # --- Writing ------------------------------------------------------------------

    def note(self, kind: str, title: str, **details: Any) -> None:
        """Add one step to the record an officer reads."""
        self.session.add(
            CaseStep(
                run_id=self.run.id,
                case_id=self.case.id,
                kind=kind,
                title=title,
                city_at=self.now,
                **details,
            )
        )

    async def act(
        self, kind: str, params: dict[str, Any], key: str, title: str, **details: Any
    ) -> bool:
        """Put an action in the outbox. The same key twice is the same action, sent once."""
        new = OutboxAction(
            id=uuid.uuid4(),
            run_id=self.run.id,
            case_id=self.case.id,
            type=kind,
            params={"type": kind, **params},
            idempotency_key=f"{self.case.city_case_id}:{key}",
            status="QUEUED",
        )
        added = await self.session.scalar(
            insert(OutboxAction)
            .values(
                id=new.id,
                run_id=new.run_id,
                case_id=new.case_id,
                type=new.type,
                params=new.params,
                idempotency_key=new.idempotency_key,
                status=new.status,
            )
            .on_conflict_do_nothing(constraint="uq_outbox_key")
            .returning(OutboxAction.id)
        )
        if added is None:
            return False
        self.actions.append(new)
        self.note("ACTION", title, status="WAITING", **details)
        return True

    async def add_evidence(
        self,
        evidence_id: str,
        kind: EvidenceKind,
        *,
        info: str | None = None,
        account_id: str | None = None,
        text: str = "",
        facts: dict[str, Any] | None = None,
    ) -> bool:
        """Store something that supports a request. False when we already have it."""
        if any(e.evidence_id == evidence_id for e in self.evidence):
            return False
        row = Evidence(
            run_id=self.run.id,
            case_id=self.case.id,
            evidence_id=evidence_id,
            kind=kind,
            info=info,
            account_id=account_id,
            text=text,
            facts=facts or {},
            at=self.now,
        )
        self.session.add(row)
        self.evidence.append(row)
        return True

    async def concerns(self, bank: str, why: str) -> None:
        """Let this bank see the case in its portal. The caller's bank outranks the others."""
        row = insert(CaseBank).values(case_id=self.case.id, bank=bank, why=why)
        keys = [CaseBank.case_id, CaseBank.bank]
        await self.session.execute(
            row.on_conflict_do_update(index_elements=keys, set_={"why": why})
            if why == "CALLER"
            else row.on_conflict_do_nothing(index_elements=keys)
        )


class CaseDesk:
    """Opens cases one look at a time, never two looks at the same case at once."""

    def __init__(
        self,
        db: Database,
        city: City,
        reader: Reader,
        library: RuleLibrary,
        city_now: Callable[[Run], datetime],
    ) -> None:
        self.db = db
        self.city = city
        self.reader = reader
        self.library = library
        self.city_now = city_now
        self.actions_added: Callable[[], None] = lambda: None  # wakes the outbox worker
        self._records: dict[uuid.UUID, BankRecords] = {}
        # Run -> case -> lock, so that a run's locks can go when it ends.
        self._case_locks: defaultdict[uuid.UUID, defaultdict[uuid.UUID, asyncio.Lock]] = (
            defaultdict(lambda: defaultdict(asyncio.Lock))
        )
        self._run_locks: defaultdict[uuid.UUID, asyncio.Lock] = defaultdict(asyncio.Lock)

    def records(self, run: Run) -> BankRecords:
        """The bank records of this run, shared by all its cases."""
        return self._records.setdefault(run.id, BankRecords(self.city, run.city_run_id))

    def run_lock(self, run: Run) -> asyncio.Lock:
        """Held while deciding which case a message belongs to, so twins don't open two."""
        return self._run_locks[run.id]

    def forget(self, run: Run) -> None:
        """Free the memory of a run that has ended. Everything that matters is stored.

        A straggler that still holds an old lock does no harm: the row lock in `open` also keeps
        two looks at one case apart.
        """
        self._case_locks.pop(run.id, None)
        self._records.pop(run.id, None)
        self._run_locks.pop(run.id, None)

    @asynccontextmanager
    async def open(
        self, run: Run, case_id: uuid.UUID, entered: Callable[[], None] = lambda: None
    ) -> AsyncIterator[CaseFile]:
        """`entered` is called once it is our turn, just before the facts are read."""
        async with self._case_locks[run.id][case_id]:
            entered()
            async with self.db.transaction() as session:
                # key_share lets the cost recorder add rows that refer to this case meanwhile.
                case = await session.get_one(Case, case_id, with_for_update={"key_share": True})
                file = CaseFile(
                    session=session,
                    run=run,
                    case=case,
                    state=CaseState.load(case.state),
                    records=self.records(run),
                    now=self.city_now(run),
                    messages=await _all(session, Message, case_id, Message.at),
                    evidence=await _all(session, Evidence, case_id, Evidence.id),
                    actions=await _all(session, OutboxAction, case_id, OutboxAction.created_at),
                    freezes=await _all(session, FreezeRecord, case_id, FreezeRecord.created_at),
                    real_minutes=await session.scalar(
                        select(Run.real_minutes).where(Run.id == run.id)
                    ),
                )
                yield file
                case.state = file.state.dump()
            self.actions_added()


async def _all(session: AsyncSession, table: Any, case_id: uuid.UUID, order: Any) -> list[Any]:
    """All rows of one table that belong to this case, in order."""
    rows = await session.scalars(select(table).where(table.case_id == case_id).order_by(order))
    return list(rows)
