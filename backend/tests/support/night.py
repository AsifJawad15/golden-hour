"""A night the test controls: the clock, the bank records, and every bank's answer.

The real workflow and a real database run against it. The test plays the banks: it looks at
what the workflow asked for in the outbox and answers in its own words. All ids are invented.
"""

import asyncio
import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.application.case_desk import CaseDesk
from app.application.handler import EventHandler
from app.application.ports import Answer, FileFacts, RuleChange, StoryOpinion
from app.domain.models import (
    CASH,
    Account,
    AccountTransfer,
    Bank,
    Claim,
    Direction,
    EvidenceKind,
    FreezeKind,
    FreezeRule,
    Intent,
    Language,
    MonthTotals,
    Policy,
    ReleaseRule,
    StoryType,
    Transfer,
)
from app.infrastructure.city.mapping import CITY_TIMEZONE
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import Case, CaseStep, InboxEvent, OutboxAction, Run

START = datetime(2027, 1, 1, 22, 50, tzinfo=CITY_TIMEZONE)
END = datetime(2027, 1, 1, 23, 55, tzinfo=CITY_TIMEZONE)
PREFIX = {"BC": Bank.BCB, "DW": Bank.DOEL, "NB": Bank.NEON, "OH": Bank.OHB, "SK": Bank.SKY}
TRACE, STATEMENT = EvidenceKind.TRACE, EvidenceKind.STATEMENT


def bank_of(account_id: str) -> str:
    """The bank an account belongs to, from the start of its id."""
    return CASH if account_id == CASH else PREFIX[account_id[:2]]


def _policy(document_id: str, bank: Bank, circular: bool, **rules: Any) -> Policy:
    """A bank document that has been in force for a long time."""
    day = date(2026, 1, 1)
    return Policy(document_id, bank, document_id, day, day, circular, **rules)


POLICIES = [
    _policy(
        "RULE-BCB",
        Bank.BCB,
        False,
        freeze_rules=(FreezeRule("RULE-BCB", FreezeKind.PERMANENT, (TRACE,)),),
        release_rule=ReleaseRule("RULE-BCB", (TRACE,)),
    ),
    _policy(
        "RULE-NEON",
        Bank.NEON,
        False,
        freeze_rules=(
            FreezeRule("RULE-NEON", FreezeKind.PERMANENT, (TRACE,), police_report_above=25_000),
        ),
        release_rule=ReleaseRule("RULE-NEON", (EvidenceKind.ACCOUNT_CHECK, STATEMENT)),
    ),
    _policy(
        "RULE-NEON-TEMP",
        Bank.NEON,
        True,
        freeze_rules=(
            FreezeRule(
                "RULE-NEON-TEMP",
                FreezeKind.TEMPORARY,
                (TRACE, STATEMENT),
                lasts_minutes=30,
                renewable=True,
                confirm_evidence=(TRACE,),
                confirm_police_report_above=25_000,
            ),
        ),
    ),
]


class Night:
    """One run with its accounts, callers and banks. It implements the `City` port itself."""

    def __init__(self, db: Database) -> None:
        """An empty city. Add accounts and payments, then let somebody write."""
        self.db = db
        self.now = START + timedelta(minutes=10)
        self.accounts: dict[str, Account] = {}
        self.payments: list[Transfer] = []
        self.files: dict[str, FileFacts] = {}
        self.claims: dict[str, Claim] = {}  # words in a text -> how the reader understands it
        self.opinion = StoryOpinion(StoryType.DECEIVED, 10, "The story fits the records.")
        self.changes: list[RuleChange] = []
        self.compared: list[str] = []  # the known thefts a new report was compared with
        self.matches: int | None = None
        self.has_models = True
        self.model_was_asked = asyncio.Event()
        self.model_is_free = asyncio.Event()  # cleared by a test that wants a slow model
        self.model_is_free.set()
        self.closed: dict[str, dict[str, Any]] = {}
        self.replies: dict[str, str] = {}
        self._cases: dict[str, str] = {}  # message id -> case id
        self._numbers = iter(range(1, 10_000))
        self.desk = CaseDesk(db, self, self, self, lambda run: self.now)
        self.handler = EventHandler(self.desk)
        self.run = Run()

    def restart(self) -> None:
        """Our service stops and starts again: everything that was only in memory is gone."""
        self.desk = CaseDesk(self.db, self, self, self, lambda run: self.now)
        self.handler = EventHandler(self.desk)

    async def begin(self) -> None:
        """Store a run whose clock is already going."""
        self.run = Run(
            id=uuid.uuid4(),
            city_url="test",
            city_run_id=f"run-{uuid.uuid4().hex[:8]}",
            status="RUNNING",
            starts_at=START,
            ends_at=END,
            seconds_per_minute=1,
            clock_started_at=START,
        )
        async with self.db.transaction() as session:
            session.add(self.run)

    # --- Setting the scene --------------------------------------------------------------

    def opens(self, account_id: str, kind: str = "PERSONAL", balance: int = 5_000) -> str:
        """An account with a few quiet months behind it."""
        months = tuple(MonthTotals(f"2026-{m:02}", 12_000, 11_000, 6) for m in range(7, 13))
        self.accounts[account_id] = Account(
            account_id, Bank(bank_of(account_id)), True, kind, date(2022, 1, 1), months,
            customer_id=f"owner-{account_id}", balance=balance,
        )  # fmt: skip
        return account_id

    def pays(self, payer: str, payee: str, amount: int, minutes_ago: float, memo: str = "") -> str:
        """A payment that many minutes before now. Returns its reference."""
        ref = f"TX-{9_000_000 + next(self._numbers)}"
        at = self.now - timedelta(minutes=minutes_ago)
        self.payments.append(
            Transfer(ref, at, amount, memo, payer, bank_of(payer), payee, bank_of(payee))
        )
        for account_id, change in ((payer, -amount), (payee, amount)):
            if account_id in self.accounts and minutes_ago < 600:
                old = self.accounts[account_id]
                self.accounts[account_id] = _with_balance(old, (old.balance or 0) + change)
        return ref

    def understands(self, words: str, intent: Intent, **fields: Any) -> None:
        """Decide how the reader understands any text that contains these words."""
        story = fields.pop("story", StoryType.DECEIVED)
        self.claims[words] = Claim(
            intent,
            story,
            Language.ENGLISH,
            0.9,
            f"Summary of: {words}",
            **{"read_by": "test"} | fields,
        )

    # --- Letting things happen -----------------------------------------------------------

    async def event(self, kind: str, **payload: Any) -> None:
        """Hand an event to the workflow, as the inbox worker would."""
        await self.handler.handle(
            self.run,
            InboxEvent(run_id=self.run.id, n=next(self._numbers), kind=kind, payload=payload),
        )

    async def writes(
        self,
        message_id: str,
        text: str,
        account: str,
        ref: str | None = None,
        files: tuple[str, ...] = (),
    ) -> None:
        """A customer who owns `account` writes to the bank, perhaps with files."""
        await self.event(
            "MESSAGE",
            id=message_id,
            bank=bank_of(account),
            customer={"id": f"owner-{account}", "name": f"Owner {account}", "accounts": [account]},
            text=text,
            transfer_ref=ref,
            attachments=[{"id": file_id, "name": f"{file_id}.pdf"} for file_id in files],
        )

    async def asked(self, kind: str, **params: Any) -> list[OutboxAction]:
        """What the workflow asked for and nobody answered yet."""
        async with self.db.transaction() as session:
            rows = await session.scalars(
                select(OutboxAction)
                .where(OutboxAction.run_id == self.run.id, OutboxAction.type == kind)
                .order_by(OutboxAction.created_at)
            )
            return [
                a
                for a in rows
                if a.status == "QUEUED" and all(a.params.get(k) == v for k, v in params.items())
            ]

    async def answers(self, kind: str, result: dict[str, Any], **params: Any) -> None:
        """A bank or a caller answers the oldest open request of this kind."""
        waiting = await self.asked(kind, **params)
        assert waiting, f"the workflow never asked for {kind} {params}"
        async with self.db.transaction() as session:
            row = await session.get_one(OutboxAction, waiting[0].id)
            row.status, row.result, row.ready_at = "DONE", result, self.now
            row.city_action_id = f"action-{next(self._numbers)}"
            action_id = row.city_action_id
        await self.event("ACTION_RESULT", action_id=action_id, result=result)

    async def says(self, info: str, text: str, evidence_id: str) -> None:
        """The caller answers a question with words."""
        result = {"status": "AVAILABLE", "evidence_id": evidence_id, "text": text}
        await self.answers("ASK_CALLER", result | {"attachments": []}, info=info)

    async def minutes_pass(self, minutes: float) -> None:
        """Move the clock and let the regular look happen."""
        self.now += timedelta(minutes=minutes)
        await self.handler.tick(self.run)

    async def case(self) -> Case:
        """The only case of this night."""
        async with self.db.transaction() as session:
            return (await session.scalars(select(Case).where(Case.run_id == self.run.id))).one()

    async def record(self) -> list[CaseStep]:
        """Every step written down tonight."""
        async with self.db.transaction() as session:
            rows = select(CaseStep).where(CaseStep.run_id == self.run.id).order_by(CaseStep.id)
            return list(await session.scalars(rows))

    # --- The City port ---------------------------------------------------------------------

    async def transfer(self, run: str, ref: str) -> Transfer | None:
        """Look a payment up."""
        return next((t for t in self.payments if t.ref == ref), None)

    async def account(self, run: str, account_id: str) -> Account | None:
        """Look an account up."""
        return self.accounts.get(account_id)

    async def account_transfers(
        self, run: str, account_id: str, since: datetime | None = None
    ) -> list[AccountTransfer]:
        """Payments of an account, newest first."""
        rows = []
        for t in sorted(self.payments, key=lambda t: t.at, reverse=True):
            if account_id not in (t.from_account, t.to_account) or (since and t.at < since):
                continue
            out = t.from_account == account_id
            other, bank = (t.to_account, t.to_bank) if out else (t.from_account, t.from_bank)
            way = Direction.OUT if out else Direction.IN
            rows.append(AccountTransfer(t.ref, t.at, way, t.amount, bank, other, t.memo))
        return rows

    async def file(self, run: str, file_id: str) -> bytes:
        """The id stands in for the file's content."""
        return file_id.encode()

    async def open_case(self, run: str, message_ids: list[str]) -> str:
        """Open a case, or return the one that already has this message."""
        return self._cases.setdefault(message_ids[0], f"case-{len(self._cases) + 1}")

    async def add_message(self, run: str, case_id: str, message_id: str) -> None:
        """Put one more message into a case."""
        self._cases[message_id] = case_id

    async def reply(self, run: str, message_id: str, text: str) -> None:
        """Keep what we told the customer."""
        self.replies[message_id] = text

    async def close_case(
        self, run: str, case_id: str, outcome: str, message: str, report: str, evidence: list[str]
    ) -> None:
        """Keep how the case ended."""
        self.closed[case_id] = {"outcome": outcome, "message": message, "report": report}

    # --- The Reader and RuleLibrary ports ------------------------------------------------------

    async def read_message(self, text: str, caller: Any, ref: str | None, ctx: Any) -> Claim:
        """The claim prepared for the last matching words of this text."""
        found = [
            (text.rfind(words), claim) for words, claim in self.claims.items() if words in text
        ]
        assert found, f"no claim prepared for: {text}"
        return max(found, key=lambda pair: pair[0])[1]

    async def read_file(self, pdf: bytes, asked_for: Any, ctx: Any) -> FileFacts:
        """The facts prepared for this file."""
        return self.files[pdf.decode()]

    async def judge_story(self, said: list[str], records: list[str], ctx: Any) -> StoryOpinion:
        """The opinion the test chose."""
        return self.opinion

    async def same_matter(self, report: str, known: list[str], ctx: Any) -> int | None:
        """The known theft the test chose, if there is any to choose from."""
        self.compared = known
        self.model_was_asked.set()
        await self.model_is_free.wait()
        return self.matches if known else None

    async def answer_question(self, question: str, *rest: Any) -> Answer:
        """A plain answer without sources."""
        return Answer("We looked it up.", (), True)

    async def policies(self, run_id: uuid.UUID) -> list[Policy]:
        """The invented rules of this night, with the changes that came during it."""
        gone = {change.withdrawn for change in self.changes}
        kept = [p for p in POLICIES if p.document_id not in gone]
        return kept + [self._changed(change) for change in self.changes]

    async def apply_change(self, run_id: uuid.UUID, change: RuleChange, ctx: Any) -> Policy:
        """A bank replaced a rule. The new one wants the caller's statement as well."""
        if change not in self.changes:
            self.changes.append(change)
        return self._changed(change)

    @staticmethod
    def _changed(change: RuleChange) -> Policy:
        """The new rule: a permanent freeze that needs a trace and a statement."""
        name, proof = change.document["id"], (TRACE, STATEMENT)
        rule = FreezeRule(name, FreezeKind.PERMANENT, proof, confirm_evidence=proof)
        release = ReleaseRule(name, (TRACE,))
        return _policy(name, change.bank, True, freeze_rules=(rule,), release_rule=release)


def _with_balance(account: Account, balance: int) -> Account:
    """The same account with another balance."""
    return replace(account, balance=balance)
