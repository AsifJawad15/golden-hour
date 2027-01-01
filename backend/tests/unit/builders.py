"""Small builders for fraud-core tests. Every id and name here is invented.

Times are written as city clock times ("23:05"); `days_ago` moves them into the past,
so a test reads like the story it tells.
"""

from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock_time

from app.domain.models import (
    CASH,
    Account,
    AccountTransfer,
    Bank,
    Caller,
    CallerInfo,
    Claim,
    Direction,
    EvidenceItem,
    EvidenceKind,
    Hop,
    Intent,
    Language,
    MonthTotals,
    StoryType,
    Transfer,
)

CITY = timezone(timedelta(hours=6))
TONIGHT = date(2027, 1, 1)
EARLIER_MONTHS = ("2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12")


def at(clock: str, days_ago: int = 0) -> datetime:
    """City time tonight, or the same clock time some days ago."""
    hour, minute = map(int, clock.split(":"))
    day = TONIGHT - timedelta(days=days_ago)
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=CITY)


def time(clock: str) -> clock_time:
    """A clock time, for rules that start or end at a certain minute."""
    return clock_time.fromisoformat(clock)


def transfer(
    ref: str,
    source: str,
    target: str,
    amount: int,
    clock: str = "22:50",
    memo: str = "",
    days_ago: int = 0,
    from_bank: str = "BCB",
    to_bank: str = "NEON",
) -> Transfer:
    """A transfer seen from outside, as the city's transfer look-up shows it."""
    return Transfer(
        ref=ref,
        at=at(clock, days_ago),
        amount=amount,
        memo=memo,
        from_account=source,
        from_bank=from_bank if source != CASH else CASH,
        to_account=target,
        to_bank=to_bank if target != CASH else CASH,
    )


def row(
    ref: str,
    direction: Direction,
    other: str | None,
    amount: int,
    clock: str = "22:50",
    memo: str | None = "",
    days_ago: int = 0,
    bank: str = "BCB",
    dealt_before: bool | None = None,
) -> AccountTransfer:
    """A transfer seen from one account, as its bank shows it."""
    return AccountTransfer(
        ref=ref,
        at=at(clock, days_ago),
        direction=direction,
        amount=amount,
        other_bank=CASH if other == CASH else bank,
        other=other,
        memo=memo,
        dealt_before=dealt_before,
    )


def money_in(ref: str, other: str | None, amount: int, clock: str = "22:50", **more):
    """A payment into the account under test."""
    return row(ref, Direction.IN, other, amount, clock, **more)


def money_out(ref: str, other: str | None, amount: int, clock: str = "23:00", **more):
    """A payment out of the account under test."""
    return row(ref, Direction.OUT, other, amount, clock, **more)


def seen_by(account: str, transfers: Sequence[Transfer]) -> list[AccountTransfer]:
    """The bank's view of one account, out of a list of transfers seen from outside."""
    rows: list[AccountTransfer] = []
    for t in transfers:
        if account == t.from_account:
            rows.append(
                AccountTransfer(
                    t.ref, t.at, Direction.OUT, t.amount, t.to_bank, t.to_account, t.memo
                )
            )
        elif account == t.to_account:
            rows.append(
                AccountTransfer(
                    t.ref, t.at, Direction.IN, t.amount, t.from_bank, t.from_account, t.memo
                )
            )
    return sorted(rows, key=lambda r: r.at, reverse=True)


def months(money: int, count: int = 8, names: Sequence[str] = EARLIER_MONTHS) -> tuple:
    """The same quiet month, several times over."""
    return tuple(MonthTotals(name, money, money - money // 20, count) for name in names)


def account(
    account_id: str = "receiver",
    type: str = "PERSONAL",
    bank: Bank = Bank.NEON,
    monthly: Sequence[MonthTotals] | None = None,
    connected: bool = True,
    **more,
) -> Account:
    """A quiet personal account, unless the test says otherwise."""
    return Account(
        account_id=account_id,
        bank=bank,
        connected=connected,
        type=type,
        opened=more.pop("opened", date(2022, 3, 1)),
        monthly=tuple(months(8_000) if monthly is None else monthly),
        **more,
    )


def claim(
    *amounts: int,
    intent: Intent = Intent.THEFT_REPORT,
    story: StoryType = StoryType.UNAUTHORIZED,
    confidence: float = 0.9,
    summary: str = "The caller reports a theft.",
    **more,
) -> Claim:
    """A theft report, unless the test says otherwise. Amounts are what the caller stated."""
    return Claim(
        intent=intent,
        story=story,
        language=Language.ENGLISH,
        confidence=confidence,
        summary=summary,
        amounts=amounts,
        **more,
    )


def caller(*accounts: str, customer_id: str = "customer-victim", bank: Bank = Bank.BCB) -> Caller:
    """Who writes. By default the owner of the account called `victim`."""
    return Caller(customer_id, "Invented Caller", bank, accounts or ("victim",))


def hop(t: Transfer, stolen: int | None = None, depth: int = 1) -> Hop:
    """A traced transfer. By default all of it is stolen and it is the theft itself."""
    return Hop(t, t.amount if stolen is None else stolen, depth)


def trace_evidence(ref: str, account_id: str = "receiver") -> EvidenceItem:
    """Evidence that stolen money reached an account."""
    return EvidenceItem(ref, EvidenceKind.TRACE, account_id=account_id)


def account_check(account_id: str = "receiver") -> EvidenceItem:
    """Evidence that we looked the account up."""
    return EvidenceItem(account_id, EvidenceKind.ACCOUNT_CHECK, account_id=account_id)


def statement(ref: str = "said-1", info: CallerInfo = CallerInfo.HOW_IT_HAPPENED) -> EvidenceItem:
    """An answer from the caller."""
    return EvidenceItem(ref, EvidenceKind.STATEMENT, info=info)


def police_report(ref: str = "file-1") -> EvidenceItem:
    """A GD copy from the caller."""
    return EvidenceItem(ref, EvidenceKind.FILE, info=CallerInfo.POLICE_REPORT)


def approval(amount: int, account_id: str = "receiver", ref: str = "ok-1") -> EvidenceItem:
    """A duty manager's approval for one account and amount."""
    return EvidenceItem(ref, EvidenceKind.APPROVAL, account_id=account_id, amount=amount)
