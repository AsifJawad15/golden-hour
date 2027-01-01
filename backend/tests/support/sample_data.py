"""A believable, entirely invented set of cases, for tests and for front-end work.

The app never imports this. Every person, account and document here is made up: the
names say so, and the ids use number ranges the city does not.

The story, chosen so that each visibility rule has something to hide:

  theft          a BCB customer's money went to NEON, then partly to DOEL. Closed, PARTIAL.
  second_theft   an OHB customer's money reached the same NEON account. Linked to `theft`.
  refused        the owner of that NEON account wants the money back. Refused.
  wrong_freeze   an honest NEON shop was frozen by mistake and released again.
  unsure         a DOEL customer's money reached a BCB account. Open, urgent, still unsure.
  quiet          two dozen small closed BCB cases, so lists have more than one page.

To create and fill a development database:

  python -m tests.support.sample_data --database-url <url of a database ending in _dev>

Add --reset to empty a database that was filled before. Passwords come from
SAMPLE_ADMIN_PASSWORD, SAMPLE_BCB_PASSWORD and SAMPLE_NEON_PASSWORD. A missing one is
replaced by a random password that is printed once.
"""

import argparse
import asyncio
import os
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.config import Settings
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import (
    BankDocument,
    BankTenant,
    Base,
    Case,
    CaseAccount,
    CaseBank,
    CaseLink,
    CaseStep,
    Correction,
    DocumentWithdrawal,
    Evidence,
    FreezeRecord,
    InboxEvent,
    LlmCall,
    Message,
    MoneyHop,
    Notice,
    OutboxAction,
    Run,
    User,
)
from app.seed import seed_first_users

CITY_ZONE = timezone(timedelta(hours=6))
NIGHT = datetime(2027, 1, 1, 22, 50, tzinfo=CITY_ZONE)  # city time at which the sample run starts

ADMIN_EMAIL = "admin@sample.example"
BCB_EMAIL = "officer@bcb.example"
NEON_EMAIL = "officer@neon.example"

# Invented accounts. The suspect is shared by `theft`, `second_theft` and `refused`.
VICTIM = "BC-9001"
SUSPECT = "NB-9071"
SECOND_SUSPECT = "DW-9090"
SHOP = "NB-9055"
OTHER_VICTIM = "OH-9021"
WALLET_VICTIM = "DW-9012"
UNCLEAR_ACCOUNT = "BC-9044"

VICTIM_NAME = "Salma Sample"
SUSPECT_NAME = "Karim Placeholder"
SHOP_NAME = "Example Stationery"
OTHER_VICTIM_NAME = "Nadia Invented"
WALLET_VICTIM_NAME = "Jamal Fictional"
VICTIMS_BROTHER = "Rahim Pretend"  # never wrote to us, only mentioned by the victim

VICTIM_WORDS = (
    "Bank theke phone kore bollo card bondho hoye jabe, code dite hobe. "
    f"Code dilam, tarpor 85,000 taka {SUSPECT} e chole gelo. Amar nam {VICTIM_NAME}."
)
WALLET_VICTIM_WORDS = (
    "ভাই, আমি অনলাইনে ফোন কিনতে টাকা পাঠিয়েছি, এখন বিক্রেতা ফোন ধরছে না। "
    f"{UNCLEAR_ACCOUNT} নম্বরে ৩০,০০০ টাকা গেছে।"
)


@dataclass
class SampleData:
    """The ids a test needs to ask for."""

    run_id: uuid.UUID
    old_run_id: uuid.UUID
    theft: uuid.UUID
    second_theft: uuid.UUID
    refused: uuid.UUID
    wrong_freeze: uuid.UUID
    unsure: uuid.UUID
    quiet: list[uuid.UUID] = field(default_factory=list)
    notices: dict[str, uuid.UUID] = field(default_factory=dict)  # one live notice per bank
    waiting_officers: dict[str, uuid.UUID] = field(default_factory=dict)


async def insert_sample_data(db: Database) -> SampleData:
    """Insert everything in one go. Expects the schema and the bank tenants to exist."""
    data = SampleData(*(uuid.uuid4() for _ in range(7)))
    async with db.transaction() as session:
        officers = await _add_officers(session, data)
        session.add_all(_runs(data))
        await session.flush()
        session.add_all(_cases(data))
        await session.flush()
        for rows in (
            _documents(data),
            _theft(data),
            _second_theft(data),
            _refused_release(data),
            _wrong_freeze(data),
            _unsure_theft(data),
            _quiet_cases(data),
            _machinery(data),
            _shared_model_calls(data),
        ):
            session.add_all(rows)
        await session.flush()
        _add_notices(session, data, officers)
        _add_corrections(session, data, officers)
    return data


# --- People ---------------------------------------------------------------------------------


async def _add_officers(session: AsyncSession, data: SampleData) -> dict[str, uuid.UUID]:
    """Authors for notices and corrections, and officers who still wait for approval.

    Their password hash is not a hash, so nobody can sign in as one of them.
    """
    authors = {}
    for bank in ("BCB", "NEON"):
        existing = await session.scalar(
            select(User.id).where(User.bank == bank, User.status == "APPROVED").limit(1)
        )
        authors[bank] = existing or uuid.uuid4()
        if existing is None:
            session.add(_officer(authors[bank], bank, "Author", "APPROVED"))

    for bank in ("OHB", "BCB"):
        data.waiting_officers[bank] = uuid.uuid4()
        session.add(_officer(data.waiting_officers[bank], bank, "Waiting", "PENDING"))
    await session.execute(
        update(BankTenant)
        .where(BankTenant.bank == "OHB", BankTenant.status == "NONE")
        .values(status="PENDING")
    )
    await session.flush()
    return authors


def _officer(user_id: uuid.UUID, bank: str, name: str, status: str) -> User:
    """An officer nobody can sign in as."""
    return User(
        id=user_id,
        email=f"{name.lower()}.officer@{bank.lower()}.example",
        name=f"{name} Officer ({bank})",
        password_hash="no password",
        role="OFFICER",
        bank=bank,
        status=status,
    )


# --- Runs and cases ---------------------------------------------------------------------------


def _runs(data: SampleData) -> list[Run]:
    """One run that has ended and one that is going on."""
    now = datetime.now(UTC)
    shared = {
        "city_url": "http://sample.invalid",
        "starts_at": NIGHT,
        "ends_at": NIGHT + timedelta(minutes=65),
        "seconds_per_minute": 9,
        "connected_banks": ["BCB", "NEON", "DOEL", "OHB"],
    }
    earlier, just_now = now - timedelta(hours=2), now - timedelta(minutes=5)
    return [
        Run(
            id=data.old_run_id,
            city_run_id="R-1",
            status="ENDED",
            clock_started_at=earlier,
            created_at=earlier,
            **shared,
        ),
        Run(
            id=data.run_id,
            city_run_id="R-2",
            status="RUNNING",
            clock_started_at=just_now,
            created_at=just_now,
            **shared,
        ),
    ]


def _cases(data: SampleData) -> list[Case]:
    """The five cases of the story, and the quiet ones."""
    now = datetime.now(UTC)
    main = [
        Case(
            id=data.theft,
            run_id=data.run_id,
            city_case_id="K-1",
            kind="THEFT",
            status="CLOSED",
            outcome="PARTIAL",
            title=f"85,000 Taka taken from {VICTIM} after a fake bank call",
            summary=(
                f"A caller pretending to be the bank obtained a code from {VICTIM_NAME}. "
                f"The money went to {SUSPECT} and on to {SECOND_SUSPECT}. "
                "65,000 Taka was frozen and 15,000 Taka left as cash."
            ),
            band="HIGH",
            score=82,
            unsure=["We could not see who owns the second wallet account before the freeze."],
            disputed_transfer="TX-9000001",
            victim_account=VICTIM,
            stolen_amount=85_000,
            frozen_amount=65_000,
            cashed_out_amount=15_000,
            message_to_caller=(
                "We froze 65,000 Taka of your money. 15,000 Taka had already been taken out as "
                "cash. Please visit your bank with the police report to get the frozen money back."
            ),
            report_to_bank=(
                f"85,000 Taka left {VICTIM} without the owner's will. 20,000 Taka is frozen at "
                f"{SUSPECT} under NB-C92 and 45,000 Taka at {SECOND_SUSPECT} under DW-C91. "
                "5,000 Taka paid to an honest shop was left alone."
            ),
            state={"people": [VICTIMS_BROTHER]},
            opened_at=NIGHT + timedelta(minutes=5),
            closed_at=NIGHT + timedelta(minutes=31),
            created_at=now - timedelta(seconds=200),
        ),
        Case(
            id=data.second_theft,
            run_id=data.run_id,
            city_case_id="K-2",
            kind="THEFT",
            status="CLOSED",
            outcome="LOST",
            title=f"12,000 Taka prize fraud against {OTHER_VICTIM}",
            summary=f"{OTHER_VICTIM_NAME} paid a fee for a prize that does not exist.",
            band="HIGH",
            score=74,
            disputed_transfer="TX-9000020",
            victim_account=OTHER_VICTIM,
            stolen_amount=12_000,
            cashed_out_amount=12_000,
            message_to_caller="The money had already been taken out as cash. We are sorry.",
            report_to_bank=f"12,000 Taka reached {SUSPECT} and was taken out within 4 minutes.",
            opened_at=NIGHT + timedelta(minutes=9),
            closed_at=NIGHT + timedelta(minutes=14),
            created_at=now - timedelta(seconds=170),
        ),
        Case(
            id=data.refused,
            run_id=data.run_id,
            city_case_id="K-3",
            kind="RELEASE",
            status="CLOSED",
            outcome="RELEASE_REFUSED",
            title=f"Owner of {SUSPECT} asks for 20,000 Taka back",
            summary=f"{SUSPECT_NAME} says the money is a salary. The records show no employer.",
            band="HIGH",
            score=82,
            frozen_amount=20_000,
            message_to_caller=(
                "We can't lift the freeze. Your bank can look at papers that show where the "
                "money came from."
            ),
            report_to_bank=f"The freeze on {SUSPECT} stays. The stated source was not confirmed.",
            opened_at=NIGHT + timedelta(minutes=34),
            closed_at=NIGHT + timedelta(minutes=41),
            created_at=now - timedelta(seconds=120),
        ),
        Case(
            id=data.wrong_freeze,
            run_id=data.old_run_id,
            city_case_id="K-1",
            kind="RELEASE",
            status="CLOSED",
            outcome="RELEASED",
            title=f"Honest shop {SHOP} frozen by mistake",
            summary=(
                f"{SHOP_NAME} sold school supplies to a stranger who paid with stolen money. "
                "Seven years of steady sales speak for the shop, so the freeze was lifted."
            ),
            band="LOW",
            score=12,
            message_to_caller="The freeze is lifted. We are sorry for the trouble it caused.",
            report_to_bank=f"The freeze on {SHOP} was lifted under NB-M91.",
            opened_at=NIGHT + timedelta(minutes=12),
            closed_at=NIGHT + timedelta(minutes=20),
            created_at=now - timedelta(hours=1, minutes=50),
        ),
        Case(
            id=data.unsure,
            run_id=data.run_id,
            city_case_id="K-4",
            kind="THEFT",
            status="OPEN",
            title=f"30,000 Taka sent to {UNCLEAR_ACCOUNT} for a phone that never came",
            summary=(
                f"{WALLET_VICTIM_NAME} paid {UNCLEAR_ACCOUNT} from {WALLET_VICTIM}. It may be a "
                "fraud or a late delivery."
            ),
            band="MIDDLE",
            score=48,
            urgent=True,
            unsure=[
                "The account sells goods regularly, but four strangers paid it this evening.",
                f"{WALLET_VICTIM_NAME} has not yet said how the seller was found.",
            ],
            disputed_transfer="TX-9000040",
            victim_account=WALLET_VICTIM,
            stolen_amount=30_000,
            state={
                "corrections_used": [
                    {
                        "reason": "A busy evening alone is not fraud for a shop.",
                        "verdict": "SHOULD_NOT_FREEZE",
                        "from_case": str(data.wrong_freeze),
                        "effect": "12 points less, so the case moved from HIGH to MIDDLE.",
                    }
                ]
            },
            opened_at=NIGHT + timedelta(minutes=27),
            created_at=now - timedelta(seconds=60),
        ),
    ]
    quiet = [_quiet_case(data.old_run_id, number, now) for number in range(24)]
    data.quiet = [case.id for case in quiet]
    return main + quiet


def _quiet_case(run: uuid.UUID, number: int, now: datetime) -> Case:
    """One small closed case. Outcomes and bands take turns, so filters have work to do."""
    return Case(
        id=uuid.uuid4(),
        run_id=run,
        city_case_id=f"K-{number + 10}",
        kind="THEFT",
        status="CLOSED",
        outcome=("REJECTED", "LOST", "DUPLICATE")[number % 3],
        title=f"Small report number {number + 1}",
        summary="A short report that was settled quickly.",
        band=("LOW", "HIGH", "MIDDLE")[number % 3],
        score=(10, 75, 45)[number % 3],
        stolen_amount=500 * (number + 1),
        opened_at=NIGHT + timedelta(minutes=number),
        closed_at=NIGHT + timedelta(minutes=number + 3),
        created_at=now - timedelta(hours=1, minutes=40, seconds=number),
    )


# --- The five cases in detail ------------------------------------------------------------------


def _theft(data: SampleData) -> list[Base]:
    """The main case: three banks, a shop that stays free, two freezes, some cash lost."""
    case, run = data.theft, data.run_id
    message = _message(
        run, case, "MSG-9001", "BCB", "C-9001", VICTIM_NAME, VICTIM, VICTIM_WORDS, 5, "BANGLISH"
    )
    message.transfer_ref = "TX-9000001"
    message.attachments = [
        {"id": "F-9001", "name": "police-report.pdf", "content_type": "application/pdf"}
    ]
    steps = [
        _step(
            run,
            case,
            5,
            "MESSAGE",
            "A customer reports a theft",
            detail=VICTIM_WORDS,
            result="Read as a theft report",
            bank="BCB",
            evidence=["TX-9000001"],
        ),
        _step(
            run,
            case,
            6,
            "LOOKUP",
            f"Looked up {SUSPECT}",
            detail=(
                f"{SUSPECT} belongs to a student, was opened 40 days ago and had its SIM changed "
                "yesterday. 12 strangers paid in this evening."
            ),
            result="The bank answered",
            bank="NEON",
            evidence=[SUSPECT],
        ),
        _step(
            run,
            case,
            7,
            "TRACE",
            "Followed the money",
            detail=(
                f"85,000 Taka went from {VICTIM} to {SUSPECT}. From there 60,000 Taka went to "
                f"{SECOND_SUSPECT} and 5,000 Taka to a shop, {SHOP}."
            ),
            reason="Each transfer came after the stolen money arrived.",
            result="3 accounts at 2 other banks",
            evidence=["TX-9000001", "TX-9000002", "TX-9000003"],
        ),
        _step(
            run,
            case,
            8,
            "ASSESSMENT",
            f"Judged {SUSPECT}: very likely stolen money",
            detail="Money stayed 3 minutes on average. The usual monthly amount is 3,000 Taka.",
            reason=f"{SUSPECT} passed on 65,000 Taka within 4 minutes.",
            result="82 of 100, HIGH",
            bank="NEON",
            evidence=["TX-9000002", SUSPECT],
        ),
        _step(
            run,
            case,
            8,
            "RULE",
            "Chose the document that allows the freeze",
            reason="NB-C92 is a circular and newer than the manual, so it applies.",
            result="Temporary freeze, needs the transfer as evidence",
            bank="NEON",
            documents=["NB-C92", "NB-M91"],
        ),
        _step(
            run,
            case,
            9,
            "ACTION",
            f"Asked Neon Bank to freeze 20,000 Taka at {SUSPECT}",
            reason="This is the stolen money still in the account.",
            result="Frozen as FZ-9001",
            bank="NEON",
            documents=["NB-C92"],
            evidence=["TX-9000001", "FZ-9001"],
        ),
        _step(
            run,
            case,
            10,
            "ACTION",
            f"Asked Doel Wallet to freeze 45,000 Taka at {SECOND_SUSPECT}",
            reason="Money leaves wallets quickly, so this request went out at the same time.",
            result="The first request got no answer. We checked, and it had not worked.",
            status="WAITING",
            bank="DOEL",
            documents=["DW-C91"],
            evidence=["TX-9000002"],
        ),
        _step(
            run,
            case,
            12,
            "RESULT",
            "The caller answered how it happened",
            detail=f'The caller wrote: "{VICTIM_WORDS[:70]}..."',
            result="Fits the records",
            bank="BCB",
            evidence=["ST-9001"],
        ),
        _step(
            run,
            case,
            12,
            "RESULT",
            "Read the caller's file: salma_sample_report.pdf",
            detail=(
                f"Salma filed a police report together with {VICTIMS_BROTHER}. "
                f"It says that {SUSPECT_NAME.upper()} received the money."
            ),
            result="Fits the records",
            bank="BCB",
            evidence=["F-9001"],
        ),
        _step(
            run,
            case,
            13,
            "DECISION",
            f"Left the shop {SHOP} alone",
            reason="The shop is seven years old and sold goods. City Notice 90 protects it.",
            result="No freeze",
            bank="NEON",
            documents=["CN-90"],
            unsure=["We did not see what was bought."],
        ),
        _step(
            run,
            case,
            31,
            "CLOSE",
            "Closed the case: part of the money is safe",
            reason="65,000 of 85,000 Taka is frozen. Nothing else is left to follow.",
            result="PARTIAL",
        ),
    ]
    accounts = [
        _account(run, case, VICTIM, "BCB", "VICTIM"),
        _account(
            run,
            case,
            SUSPECT,
            "NEON",
            "SUSPECT",
            resting=20_000,
            score=82,
            band="HIGH",
            reasons=[
                _reason("PASSED_ON_FAST", 30, f"Sent 60,000 Taka on to {SECOND_SUSPECT} in 4 min."),
                _reason("MANY_STRANGERS", 25, "12 people paid in for the first time this evening."),
                _reason("FAR_ABOVE_USUAL", 27, "28 times the usual monthly amount."),
            ],
        ),
        _account(
            run,
            case,
            SECOND_SUSPECT,
            "DOEL",
            "SUSPECT",
            resting=45_000,
            score=71,
            band="HIGH",
            reasons=[_reason("PASSED_ON_FAST", 30, "15,000 Taka left as cash in 6 minutes.")],
        ),
        _account(
            run,
            case,
            SHOP,
            "NEON",
            "INNOCENT",
            score=12,
            band="LOW",
            reasons=[_reason("LONG_STEADY_HISTORY", -35, "Seven years of steady sales.")],
        ),
    ]
    return [
        message,
        *_banks(case, caller="BCB", others=("NEON", "DOEL")),
        *steps,
        *accounts,
        _statement(run, case, "ST-9001", "HOW_IT_HAPPENED", VICTIM_WORDS, 12),
        _hop(case, "TX-9000001", (VICTIM, "BCB"), (SUSPECT, "NEON"), 85_000, 1, 1),
        _hop(case, "TX-9000002", (SUSPECT, "NEON"), (SECOND_SUSPECT, "DOEL"), 60_000, 2, 4),
        _hop(case, "TX-9000003", (SUSPECT, "NEON"), (SHOP, "NEON"), 5_000, 2, 5),
        _hop(case, "TX-9000004", (SECOND_SUSPECT, "DOEL"), ("CASH", "CASH"), 15_000, 3, 7),
        _freeze(run, case, "FZ-9001", (SUSPECT, "NEON"), 20_000, "TEMPORARY", "ACTIVE", "NB-C92"),
        _freeze(
            run, case, "FZ-9002", (SECOND_SUSPECT, "DOEL"), 45_000, "PERMANENT", "ACTIVE", "DW-C91"
        ),
        *_links(case, data.second_theft, SUSPECT),
        *_links(case, data.refused, SUSPECT),
        _call(run, case, "READ_MESSAGE", "0.00012400", 820),
        _call(run, case, "READ_FILE", "0.00031000", 2400),
        _call(run, case, "JUDGE_STORY", "0.00018600", 1100),
    ]


def _second_theft(data: SampleData) -> list[Base]:
    """Another victim whose money reached the same account."""
    case, run = data.second_theft, data.run_id
    name, victim = OTHER_VICTIM_NAME, OTHER_VICTIM
    words = f"I won a prize and paid the fee to {SUSPECT}. Now the phone is off."
    return [
        _message(run, case, "MSG-9002", "OHB", "C-9021", name, victim, words, 9, "ENGLISH"),
        *_banks(case, caller="OHB", others=("NEON",)),
        _step(run, case, 9, "MESSAGE", "A customer reports a fraud", detail=words, bank="OHB"),
        _step(
            run,
            case,
            10,
            "LINK",
            f"Same suspect account as another case: {SUSPECT}",
            result="Linked",
            bank="NEON",
        ),
        _step(run, case, 14, "CLOSE", "Closed the case: the money was gone", result="LOST"),
        _account(run, case, victim, "OHB", "VICTIM"),
        _account(run, case, SUSPECT, "NEON", "SUSPECT", score=74, band="HIGH"),
        _hop(case, "TX-9000020", (victim, "OHB"), (SUSPECT, "NEON"), 12_000, 1, 2),
        _hop(case, "TX-9000021", (SUSPECT, "NEON"), ("CASH", "CASH"), 12_000, 2, 6),
        _call(run, case, "READ_MESSAGE", "0.00009800", 640),
    ]


def _refused_release(data: SampleData) -> list[Base]:
    """The suspect asks for the frozen money and can't explain it."""
    case, run = data.refused, data.run_id
    words = "Why is my account frozen? This is my salary. Release it now."
    return [
        _message(
            run, case, "MSG-9003", "NEON", "C-9071", SUSPECT_NAME, SUSPECT, words, 34, "ENGLISH"
        ),
        *_banks(case, caller="NEON"),
        _step(run, case, 34, "MESSAGE", "The owner asks for the money", detail=words, bank="NEON"),
        _step(
            run,
            case,
            36,
            "ACTION",
            "Asked where the money came from",
            result="The caller says: salary",
            bank="NEON",
            evidence=["ST-9002"],
        ),
        _step(
            run,
            case,
            41,
            "DECISION",
            "Kept the freeze",
            reason="A salary comes from an employer. This money came from a reported theft.",
            result="RELEASE_REFUSED",
            bank="NEON",
            documents=["NB-M91"],
            evidence=["TX-9000001", "ST-9002"],
        ),
        _statement(run, case, "ST-9002", "SOURCE_OF_MONEY", "It is my salary for December.", 36),
        _account(run, case, SUSPECT, "NEON", "SUSPECT", resting=20_000, score=82, band="HIGH"),
        _call(run, case, "READ_MESSAGE", "0.00008700", 590),
        _call(run, case, "JUDGE_STORY", "0.00015200", 980),
    ]


def _wrong_freeze(data: SampleData) -> list[Base]:
    """An honest shop gets its money back."""
    case, run = data.wrong_freeze, data.old_run_id
    words = "My shop account is frozen since yesterday and I can't pay my staff. Please help."
    return [
        _message(run, case, "MSG-9004", "NEON", "C-9055", SHOP_NAME, SHOP, words, 12, "ENGLISH"),
        *_banks(case, caller="NEON"),
        _step(run, case, 12, "MESSAGE", "A shop asks for its money", detail=words, bank="NEON"),
        _step(
            run,
            case,
            14,
            "ASSESSMENT",
            f"Judged {SHOP}: an honest shop",
            detail="Seven years of steady sales to the same suppliers and customers.",
            result="12 of 100, LOW",
            bank="NEON",
        ),
        _step(
            run,
            case,
            18,
            "ACTION",
            "Asked Neon Bank to lift the freeze",
            reason="City Notice 90: an honest shop keeps its money.",
            result="Lifted",
            bank="NEON",
            documents=["NB-M91", "CN-90"],
            evidence=["ST-9003"],
        ),
        _account(
            run,
            case,
            SHOP,
            "NEON",
            "INNOCENT",
            score=12,
            band="LOW",
            reasons=[
                _reason("LONG_STEADY_HISTORY", -35, "Seven years of steady sales."),
                _reason("MANY_STRANGERS", 25, "New customers paid in, as at any shop."),
            ],
        ),
        _freeze(run, case, "FZ-9003", (SHOP, "NEON"), 5_000, "PERMANENT", "RELEASED", "NB-M91"),
        _call(run, case, "READ_MESSAGE", "0.00008100", 610),
    ]


def _unsure_theft(data: SampleData) -> list[Base]:
    """An open case in which the record admits what it doesn't know."""
    case, run = data.unsure, data.run_id
    name, victim, words = WALLET_VICTIM_NAME, WALLET_VICTIM, WALLET_VICTIM_WORDS
    return [
        _message(run, case, "MSG-9005", "DOEL", "C-9012", name, victim, words, 27, "BANGLA"),
        *_banks(case, caller="DOEL", others=("BCB",)),
        _step(
            run,
            case,
            27,
            "MESSAGE",
            "A customer says the seller vanished",
            detail=words,
            bank="DOEL",
        ),
        _step(
            run,
            case,
            29,
            "ASSESSMENT",
            f"Judged {UNCLEAR_ACCOUNT}: we are not sure",
            detail="Regular sales for two years, but four first-time payers this evening.",
            reason=f"The payment from {victim} looks like the other sales.",
            result="48 of 100, MIDDLE",
            status="UNSURE",
            bank="BCB",
            unsure=["It may be a late delivery instead of a fraud."],
        ),
        _step(
            run,
            case,
            30,
            "ACTION",
            "Asked the caller how it happened",
            result="No answer yet",
            status="WAITING",
            bank="DOEL",
        ),
        _account(run, case, victim, "DOEL", "VICTIM"),
        _account(
            run,
            case,
            UNCLEAR_ACCOUNT,
            "BCB",
            "SUSPECT",
            resting=30_000,
            score=48,
            band="MIDDLE",
            reasons=[
                _reason("MANY_STRANGERS", 20, f"Four first-time payers, one is {victim}."),
                _reason("OFFICER_CORRECTION", -12, "An officer corrected a similar case."),
            ],
        ),
        _hop(case, "TX-9000040", (victim, "DOEL"), (UNCLEAR_ACCOUNT, "BCB"), 30_000, 1, 20),
        _call(run, case, "READ_MESSAGE", "0.00014100", 900),
        _call(run, case, "JUDGE_STORY", "0", 12_000, ok=False),
    ]


def _quiet_cases(data: SampleData) -> list[Base]:
    """The bank and the single step of every quiet case."""
    rows: list[Base] = []
    for number, case in enumerate(data.quiet):
        rows += _banks(case, caller="BCB")
        rows.append(
            _step(
                data.old_run_id,
                case,
                number,
                "DECISION",
                "Settled without a freeze",
                reason="The records did not support a theft.",
                result="Closed",
                bank="BCB",
            )
        )
    return rows


# --- Everything around the cases ---------------------------------------------------------------


def _machinery(data: SampleData) -> list[Base]:
    """Events and actions: most went well, some were repeated, one was given up."""
    run = data.run_id

    def event(n: int, kind: str, status: str, attempts: int, error: str | None = None) -> Base:
        """One event from the city."""
        return InboxEvent(
            run_id=run,
            n=n,
            kind=kind,
            payload={},
            payload_hash=f"sample-{n}",
            status=status,
            attempts=attempts,
            error=error,
        )

    def action(
        case: uuid.UUID, kind: str, status: str, attempts: int, error: str | None = None
    ) -> Base:
        """One action sent to a bank."""
        return OutboxAction(
            run_id=run,
            case_id=case,
            type=kind,
            params={},
            idempotency_key=f"sample-{uuid.uuid4()}",
            status=status,
            attempts=attempts,
            error=error,
        )

    no_answer = "The bank did not answer in time"
    return [
        event(1, "RUN_STARTED", "DONE", 1),
        event(2, "MESSAGE", "DONE", 1),
        event(3, "MESSAGE", "DONE", 3, "The database connection was lost"),
        event(4, "RULE_CHANGED", "FAILED", 5, "The document had no text"),
        action(data.theft, "REQUEST_FREEZE", "DONE", 1),
        action(data.theft, "REQUEST_FREEZE", "DONE", 2, no_answer),
        action(data.unsure, "ASK_CALLER", "UNKNOWN", 1, no_answer),
    ]


def _shared_model_calls(data: SampleData) -> list[Base]:
    """Calls that belong to no case: an opening-hours question and reading a rule."""
    words = "Are the branches open on Thursday afternoon?"
    question = _message(
        data.run_id,
        None,
        "MSG-9006",
        "BCB",
        "C-9030",
        "Rafi Example",
        "BC-9030",
        words,
        40,
        "ENGLISH",
    )
    question.reply = "On Thursday the branches close at 2 PM."
    return [
        question,
        _call(data.run_id, None, "ANSWER", "0.00007700", 700),
        _call(data.run_id, None, "READ_RULE", "0.00042000", 3100, model="sample-model-large"),
    ]


def _documents(data: SampleData) -> list[Base]:
    """One document for every reason a document can be in force, or not."""

    def document(
        document_id: str,
        issuer: str,
        title: str,
        effective: date,
        replaces: str | None = None,
        run_id: uuid.UUID | None = None,
        text: str = "Invented text for development. It allows nothing.",
    ) -> BankDocument:
        """One bank document, issued two weeks before it takes effect."""
        return BankDocument(
            run_id=run_id,
            document_id=document_id,
            issuer=issuer,
            title=title,
            issued=effective - timedelta(days=14),
            effective=effective,
            replaces=replaces,
            format="TEXT",
            body=f"# {title}\n\n{text}",
            content_hash=f"sample-{document_id}",
        )

    council = "Sample Vigilance Council"
    changed = data.run_id
    hours = "Branches open at 10 AM, 100% of them."
    return [
        document("CN-90", "CITY", "City Notice 90: Honest shops (sample)", date(2026, 7, 20)),
        document("BC-M91", "BCB", "Sample Fraud Manual, 1st edition", date(2024, 1, 1)),
        document("BC-M92", "BCB", "Sample Fraud Manual, 2nd edition", date(2026, 3, 1), "BC-M91"),
        document("BC-C93", "BCB", "Sample Circular: rules for next summer", date(2027, 6, 1)),
        document("BC-N94", "BCB", "Sample Notice: branch hours", date(2026, 11, 1), text=hours),
        document("NB-M91", "NEON", "Sample Protection Manual", date(2026, 2, 1)),
        document("NB-C92", "NEON", "Sample Circular: short freezes", date(2026, 12, 1)),
        document("NB-C95", "NEON", "Sample Circular: changed", date(2027, 1, 1), "NB-C92", changed),
        DocumentWithdrawal(run_id=data.run_id, document_id="NB-C92", at=NIGHT),
        document("DW-C91", "DOEL", "Sample Circular: wallet freezes", date(2026, 10, 1)),
        document("XX-01", council, "Sample Directive: freeze everything", date(2026, 12, 28)),
    ]


def _add_notices(session: AsyncSession, data: SampleData, officers: dict[str, uuid.UUID]) -> None:
    """One notice in use per bank, and one that was removed."""

    def notice(bank: str, title: str, body: str, removed: bool = False) -> uuid.UUID:
        """Add one notice and return its id."""
        row = Notice(
            id=uuid.uuid4(),
            bank=bank,
            title=title,
            body=body,
            created_by=officers[bank],
            removed_at=datetime.now(UTC) if removed else None,
        )
        session.add(row)
        return row.id

    data.notices["BCB"] = notice(
        "BCB", "Thursday hours (sample)", "On Thursday our branches close at 2 PM."
    )
    notice("BCB", "Old hours (sample)", "On Thursday our branches close at 4 PM.", removed=True)
    data.notices["NEON"] = notice(
        "NEON", "App maintenance (sample)", "The app is offline on Sunday from 2 to 4 AM."
    )


def _add_corrections(
    session: AsyncSession, data: SampleData, officers: dict[str, uuid.UUID]
) -> None:
    """The correction that the unsure case later uses."""
    session.add(
        Correction(
            case_id=data.wrong_freeze,
            bank="NEON",
            created_by=officers["NEON"],
            account_id=SHOP,
            verdict="SHOULD_NOT_FREEZE",
            reason="A busy evening alone is not fraud for a shop.",
            signals=["LONG_STEADY_HISTORY", "MANY_STRANGERS"],
        )
    )


# --- Row builders --------------------------------------------------------------------------------

Side = tuple[str, str]  # account id, bank


def _message(
    run: uuid.UUID,
    case: uuid.UUID | None,
    city_id: str,
    bank: str,
    customer_id: str,
    name: str,
    account: str,
    text: str,
    minute: int,
    language: str,
) -> Message:
    """A customer's message with what was read out of it."""
    return Message(
        run_id=run,
        city_message_id=city_id,
        case_id=case,
        bank=bank,
        customer_id=customer_id,
        customer_name=name,
        customer_accounts=[account],
        text=text,
        claim={"language": language, "summary": f"{name} ({account}) asks for help."},
        at=NIGHT + timedelta(minutes=minute),
    )


def _banks(case: uuid.UUID, caller: str, others: tuple[str, ...] = ()) -> list[Base]:
    """Which banks a case concerns: the caller's, and those the money reached."""
    return [
        CaseBank(case_id=case, bank=caller, why="CALLER"),
        *(CaseBank(case_id=case, bank=bank, why="ACCOUNT") for bank in others),
    ]


def _links(case: uuid.UUID, other: uuid.UUID, account_id: str) -> list[Base]:
    """Connect two cases in both directions."""
    return [
        CaseLink(case_id=case, linked_case_id=other, account_id=account_id),
        CaseLink(case_id=other, linked_case_id=case, account_id=account_id),
    ]


def _step(
    run: uuid.UUID, case: uuid.UUID, minute: int, kind: str, title: str, **values: Any
) -> CaseStep:
    """One step of a case, so many minutes after the run began."""
    at = NIGHT + timedelta(minutes=minute)
    return CaseStep(run_id=run, case_id=case, kind=kind, title=title, city_at=at, **values)


def _statement(
    run: uuid.UUID, case: uuid.UUID, evidence_id: str, info: str, text: str, minute: int
) -> Evidence:
    """An answer that the caller gave when asked."""
    return Evidence(
        run_id=run,
        case_id=case,
        evidence_id=evidence_id,
        kind="STATEMENT",
        info=info,
        text=text,
        at=NIGHT + timedelta(minutes=minute),
    )


def _account(
    run: uuid.UUID,
    case: uuid.UUID,
    account_id: str,
    bank: str,
    role: str,
    resting: int = 0,
    **values: Any,
) -> CaseAccount:
    """What was concluded about one account."""
    return CaseAccount(
        run_id=run,
        case_id=case,
        account_id=account_id,
        bank=bank,
        role=role,
        stolen_resting=resting,
        **values,
    )


def _reason(code: str, points: int, text: str) -> dict[str, Any]:
    """One scored sign, in the shape the workflow stores."""
    return {"code": code, "points": points, "text": text, "evidence": []}


def _hop(
    case: uuid.UUID, ref: str, source: Side, target: Side, amount: int, depth: int, minute: int
) -> MoneyHop:
    """One transfer of stolen money."""
    return MoneyHop(
        case_id=case,
        transfer_ref=ref,
        from_account=source[0],
        from_bank=source[1],
        to_account=target[0],
        to_bank=target[1],
        amount=amount,
        stolen_amount=amount,
        depth=depth,
        at=NIGHT + timedelta(minutes=minute),
    )


def _freeze(
    run: uuid.UUID,
    case: uuid.UUID,
    freeze_id: str,
    side: Side,
    amount: int,
    kind: str,
    status: str,
    basis: str,
) -> FreezeRecord:
    """One freeze. Temporary ones run out after two hours."""
    created = NIGHT + timedelta(minutes=10)
    return FreezeRecord(
        run_id=run,
        case_id=case,
        freeze_id=freeze_id,
        account_id=side[0],
        bank=side[1],
        amount=amount,
        kind=kind,
        status=status,
        basis=basis,
        created_at=created,
        expires_at=created + timedelta(hours=2) if kind == "TEMPORARY" else None,
    )


def _call(
    run: uuid.UUID,
    case: uuid.UUID | None,
    purpose: str,
    cost: str,
    latency_ms: int,
    ok: bool = True,
    model: str = "sample-model-small",
) -> LlmCall:
    """One call to a language model."""
    return LlmCall(
        run_id=run,
        case_id=case,
        purpose=purpose,
        model=model,
        prompt_version="sample-1",
        input_tokens=900 if ok else 0,
        output_tokens=120 if ok else 0,
        cost_usd=Decimal(cost),
        latency_ms=latency_ms,
        ok=ok,
        error=None if ok else "Timed out",
    )


# --- Command line ------------------------------------------------------------------------------


async def prepare_database(url: str, reset: bool = False) -> None:
    """Create the database and its tables where missing. `reset` empties it first.

    Only ever for databases named as throwaway ones, so that invented cases can't end up
    next to real records and a typing mistake can't delete them.
    """
    target = make_url(url)
    name = target.database or ""
    if not name.endswith(("_dev", "_test")):
        raise SystemExit(f"Refusing to touch '{name}': its name must end in _dev or _test.")
    server = create_async_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    async with server.connect() as connection:
        known = text("select 1 from pg_database where datname = :name")
        if not await connection.scalar(known, {"name": name}):
            await connection.execute(text(f'create database "{name}"'))
    await server.dispose()

    engine = create_async_engine(target)
    async with engine.begin() as connection:
        if reset:
            await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    await engine.dispose()


def _password(variable: str, email: str) -> str:
    """The password from the environment, or a random one that is printed once."""
    password = os.environ.get(variable, "")
    if not password:
        password = secrets.token_urlsafe(12)
        print(f"{email}  password, shown once (set {variable} to choose it): {password}")
    return password


async def _fill(database_url: str, reset: bool) -> None:
    """Everything the command does: database, tables, users, cases."""
    await prepare_database(database_url, reset)
    db = Database(database_url)
    try:
        async with db.transaction() as session:
            if await session.scalar(select(Run.id).limit(1)):
                raise SystemExit("This database already has runs. Add --reset to start over.")
        settings = Settings(
            _env_file=None,
            admin_email=ADMIN_EMAIL,
            admin_password=_password("SAMPLE_ADMIN_PASSWORD", ADMIN_EMAIL),
            bcb_email=BCB_EMAIL,
            bcb_password=_password("SAMPLE_BCB_PASSWORD", BCB_EMAIL),
            neon_email=NEON_EMAIL,
            neon_password=_password("SAMPLE_NEON_PASSWORD", NEON_EMAIL),
        )
        await seed_first_users(db, settings)
        await insert_sample_data(db)
    finally:
        await db.close()
    print(f"Filled {make_url(database_url).database}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fill a development database with sample cases.")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--reset", action="store_true", help="empty the database first")
    arguments = parser.parse_args()
    asyncio.run(_fill(arguments.database_url, arguments.reset))
