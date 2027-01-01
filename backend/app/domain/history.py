"""Shared ways of reading an account's transfers: what counts, and what is habit.

Every account carries background noise: tea, bus fares, small gifts with random memos.
It means nothing, so all fraud modules ask the same questions here and get the same
answer to "is this payment big enough to matter" and "did they deal before tonight".
"""

from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from statistics import median

from app.domain.models import CASH, Account, AccountTransfer, Direction, MonthTotals

MATERIAL_TAKA = 2_500  # everyday shopping in the records stays below this
SMALL_CASE_SHARE = 4  # for a small theft, a quarter of it already matters
CLEARLY_LARGER = 1.5  # half as much again is more than normal variation

# Payments of the last day belong to the same story, so they don't show an old relationship:
# a fraudster's victim often pays twice in one evening.
# What passing stolen money on looks like. Used for the score of an account and for the trail.
WITHIN_THE_HOUR = timedelta(hours=1)  # CN-03, 2 and BC-C08
MANY_PAYEES = 4  # this many strangers paid within the hour: money is being scattered
MOST_OF_IT = 0.70  # share of the money that must leave to call it passed on
ESTABLISHED_AFTER = timedelta(hours=24)


def words(text: str | None) -> frozenset[str]:
    """Lower-case words. Splits on punctuation only: \\w would cut Bangla vowel signs off."""
    cleaned = "".join(" " if c in ".,;:!?()[]{}'\"/\\-_#।" else c for c in (text or "").lower())
    return frozenset(cleaned.split())


# Memo words that speak of a deal between two people who know each other.
DEAL_WORDS = words(
    "advance baki balance due kisti installment instalment booking deposit order price dam "
    "invoice dhar loan dena pawna বাকি অগ্রিম কিস্তি দাম ধার পাওনা দেনা"
)
# Memo words by the source of money a caller can state. Used to compare words with records.
MEMO_TOPICS: dict[str, frozenset[str]] = {
    "SALARY": words("salary beton wage wages payroll bonus tuition honorarium বেতন টিউশন টিউশনি"),
    "SALE": words(
        "sale sales sold order invoice stock goods product supplier purchase price malamal "
        "বিক্রি মালামাল দাম"
    ),
    "RENT": words("rent bhara vara ভাড়া ভাড়া"),
    "LOAN": words("loan dhar rin ঋণ ধার"),
    "FAMILY": words("family remittance khoroch basa gift পরিবার খরচ"),
}
PURCHASE_WORDS = (
    DEAL_WORDS
    | MEMO_TOPICS["SALE"]
    | MEMO_TOPICS["RENT"]
    | words("bill bazar fee fees recharge বাজার বিল")
)


def material_floor(reference: int) -> int:
    """The smallest amount that matters in a case about `reference` Taka."""
    return min(MATERIAL_TAKA, max(1, reference // SMALL_CASE_SHARE))


def party(t: AccountTransfer) -> str | None:
    """The other side: an account, CASH, or None when the bank doesn't say."""
    return CASH if CASH in (t.other, t.other_bank) else t.other


def material(
    history: Iterable[AccountTransfer], direction: Direction, floor: int
) -> list[AccountTransfer]:
    """Payments in one direction that are large enough to matter."""
    return [t for t in history if t.direction == direction and t.amount >= floor]


def before(history: Iterable[AccountTransfer], moment: datetime) -> list[AccountTransfer]:
    """What happened early enough to count as an established past at `moment`."""
    return [t for t in history if t.at < moment - ESTABLISHED_AFTER]


def memo_topic(memo: str | None) -> str | None:
    """The source of money a memo speaks of, such as SALARY, or None."""
    found = words(memo)
    return next((topic for topic, known in MEMO_TOPICS.items() if found & known), None)


def about_the_same(a: int, b: int, tolerance: float = 0.05) -> bool:
    """People round when they talk about money: 34,850 becomes '35 thousand'."""
    return abs(a - b) <= tolerance * max(a, b)


def months_paid(payments: Iterable[AccountTransfer]) -> int:
    """In how many calendar months these payments were made."""
    return len({(t.at.year, t.at.month) for t in payments})


# --- What a normal month looks like -----------------------------------------------------


def earlier_months(account: Account, moment: datetime) -> list[MonthTotals]:
    """Months before the current one. The current month would already contain the theft."""
    current = f"{moment.year:04}-{moment.month:02}"
    return [m for m in account.monthly if m.month < current and m.count > 0]


def typical_month_in(account: Account, moment: datetime) -> int | None:
    """Median, because one festival month must not make the other months look suspicious."""
    received = [m.money_in for m in earlier_months(account, moment)]
    return int(median(received)) if received else None


def has_steady_trade(account: Account, moment: datetime) -> bool:
    """Regular movement in at least two earlier months.

    Two, not six: a shop that opened recently is as honest as an old one, and age proves
    nothing either way (BC-C08). A dormant account with a few movements does not qualify.
    """
    active = [m for m in earlier_months(account, moment) if m.count >= 4 and m.money_in > 0]
    return len(active) >= 2 and sum(m.count for m in active) >= 15


def moves_both_ways(account: Account, moment: datetime) -> bool:
    """A genuine agent takes money in and gives it out every month (DW-M02, section 3)."""
    active = [m for m in earlier_months(account, moment) if m.money_in and m.money_out]
    balanced = [
        m for m in active if min(m.money_in, m.money_out) * 2 >= max(m.money_in, m.money_out)
    ]
    return len(balanced) >= 2 and sum(m.count for m in balanced) >= 15


def largest_payment_in(history: Sequence[AccountTransfer]) -> int:
    """The largest amount that ever arrived, 0 for an empty history."""
    return max((t.amount for t in history if t.direction == Direction.IN), default=0)
