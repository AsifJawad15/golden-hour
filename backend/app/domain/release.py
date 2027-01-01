"""Judge a request to lift a freeze: was it a mistake, or is somebody lying?

Owning the account is not a reason (BC-M04, 2.2): a mule owns the account too. What counts
is whether the frozen payment fits the records: the same payer paid before, the words match
the memo, and the account lives the way its owner says (NB-M03, 2.2 and OH-M05, 2.2). When
words and records disagree, the freeze stays (NB-M03, 2.3).

A wrong freeze hurts: a shop could not pay its staff (CN-03, 4). So an honest business is
released even if its customer paid with stolen money (CN-03, 3).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.domain.history import (
    CLEARLY_LARGER,
    MEMO_TOPICS,
    about_the_same,
    before,
    has_steady_trade,
    largest_payment_in,
    material,
    material_floor,
    memo_topic,
    months_paid,
    party,
    typical_month_in,
    words,
)
from app.domain.models import (
    CASH,
    Account,
    AccountTransfer,
    Assessment,
    Band,
    Claim,
    Direction,
    Freeze,
    Reason,
    Transfer,
)

RELEASE_FROM = 30  # needs more than one weak sign: a wrong release loses the money for good

POINTS = {
    # Speaks for release
    "HONEST_TRADE": 45,  # steady business, and the payment fits its size (CN-03, 3)
    "REGULAR_PAYER": 40,  # the payer paid in at least two earlier months (OH-M05, 2.2)
    "PAID_BEFORE": 20,  # the payer paid once before
    "USUAL_AMOUNT": 10,  # about as much as earlier payments of the same payer
    "WORDS_MATCH_MEMO": 10,  # the memo speaks of what the caller says
    "NO_THEFT_SIGNS": 10,  # our own assessment of the account is low
    "PAPER_FITS": 50,  # an invoice, contract or payslip names this payment's exact amount
    # Speaks against release
    "NEVER_PAID_BEFORE": -20,  # a first payment can't show that it is regular money
    "INCOME_UNSUPPORTED": -30,  # salary or rent, yet the payer never paid (NB-M03, 2.2)
    "EMPLOYER_IS_ANOTHER": -20,  # the real salary always came from somebody else
    "MEMO_DISAGREES": -25,  # the memo speaks of something else (NB-M03, 2.3)
    "PAPER_DISAGREES": -30,  # the paper speaks of another amount or transaction
    "VICTIM_REPORTED": -25,  # somebody says that this very payment was stolen
    "SOME_THEFT_SIGNS": -15,
    "STRONG_THEFT_SIGNS": -50,
}
# Papers that give a reason for a payment. A transfer receipt only repeats what the bank's own
# record says, and a thief has one too. A police report tells a victim's side.
REASON_PAPERS = frozenset({"INVOICE", "PAYSLIP"})
REGULAR_MONTHS = 2  # a payer who paid in this many earlier months pays regularly
REGULAR_INCOME = frozenset({"SALARY", "RENT"})  # these come from the same payer each month


class ReleaseVerdict(StrEnum):
    """What to do with a request to lift a freeze."""

    RELEASE = "RELEASE"
    REFUSE = "REFUSE"
    ASK_SOURCE = "ASK_SOURCE"  # the caller hasn't said where the money came from


@dataclass(frozen=True, slots=True)
class ReleaseAssessment:
    """The verdict with every point that led to it."""

    verdict: ReleaseVerdict
    score: int  # positive speaks for release
    reasons: tuple[Reason, ...]
    frozen_payment: str | None  # the transfer whose money is frozen
    unsure: tuple[str, ...] = ()


def find_frozen_payment(
    freeze: Freeze, history: Sequence[AccountTransfer]
) -> AccountTransfer | None:
    """The incoming payment that the freeze most likely holds.

    A bank freezes the amount that arrived, so the latest payment of exactly that amount is
    meant. If part had already left, it is the latest payment that was at least as large.
    """
    large_enough = material(history, Direction.IN, freeze.amount)
    exact = [t for t in large_enough if t.amount == freeze.amount]
    return max(exact or large_enough, key=lambda t: (t.at, t.ref), default=None)


def assess_release(
    account: Account,
    history: Sequence[AccountTransfer],
    freeze: Freeze,
    frozen_payment: AccountTransfer | None,
    statement: Claim | None,
    theft_assessment: Assessment | None = None,
    victim_reported: Transfer | None = None,
    paper_fits: bool | None = None,
    own_words: str = "",
) -> ReleaseAssessment:
    """Owning the account is not a reason to release. The records must support the story.

    `statement` is what the model read, `own_words` what the caller really wrote. A tutor paid
    by a pupil's father may be read as SALARY today and as FAMILY tomorrow. So the words are
    compared with the memo as well, and one label never outvotes months of payments.

    `paper_fits` tells whether a paper from the caller agrees with the bank's record of this
    payment. It lets somebody prove a first sale, which no bank record could ever show.
    """
    ref = frozen_payment.ref if frozen_payment else None
    source = _stated_source(statement, frozen_payment)
    if source is None:
        text = "The caller has not said where the money came from."
        return ReleaseAssessment(ReleaseVerdict.ASK_SOURCE, 0, (), ref, (text,))
    if frozen_payment is None:
        text = f"We could not find the payment behind the frozen {freeze.amount:,} Tk."
        return ReleaseAssessment(ReleaseVerdict.REFUSE, 0, (), None, (text,))

    past = before(history, frozen_payment.at)
    earlier = [t for t in past if _same_source(t, frozen_payment)]
    trade = account.type == "BUSINESS" and _fits_trade(account, past, frozen_payment)
    reasons = [
        *_about_the_payer(earlier, frozen_payment, trade),
        *_about_the_words(source, words(own_words), past, earlier, frozen_payment),
        *_about_theft(theft_assessment, victim_reported, frozen_payment),
        *_about_the_paper(paper_fits, frozen_payment),
    ]
    score = sum(r.points for r in reasons)
    verdict = ReleaseVerdict.RELEASE if score >= RELEASE_FROM else ReleaseVerdict.REFUSE
    unsure = _unsure(account, past, source, verdict, {r.code for r in reasons})
    if _names_another_source(source, frozen_payment) and months_paid(earlier) >= REGULAR_MONTHS:
        unsure += (
            "The memo and the caller name the source differently. The regular payer counts.",
        )
    return ReleaseAssessment(verdict, score, tuple(reasons), ref, unsure)


def _reason(code: str, text: str, *evidence: str) -> Reason:
    """A reason with its points from the table, so text and score can't drift apart."""
    return Reason(code, POINTS[code], text, evidence)


def _stated_source(statement: Claim | None, payment: AccountTransfer | None) -> str | None:
    """What the caller says about the money, in the codes the reader uses.

    If the reader found no code, the caller may still have named the source in words, for
    example "tuition". Saying only "it's my money" names no source.
    """
    if statement is None:
        return None
    if statement.money_source:
        return statement.money_source
    told = words(statement.summary)
    if payment and told & _telling_words(payment.memo):
        return "OTHER"
    return next((topic for topic, known in MEMO_TOPICS.items() if told & known), None)


def _telling_words(memo: str | None) -> frozenset[str]:
    """Memo words long enough to mean something when the caller repeats them."""
    return frozenset(w for w in words(memo) if len(w) >= 4)


def _same_source(t: AccountTransfer, payment: AccountTransfer) -> bool:
    """Cash has no sender, so there the memo has to tell that it is the same source."""
    if t.direction != Direction.IN or party(t) is None or party(t) != party(payment):
        return False
    if t.amount < material_floor(payment.amount):
        return False
    return party(t) != CASH or bool(words(t.memo) & words(payment.memo))


def _fits_trade(account: Account, past: Sequence[AccountTransfer], t: AccountTransfer) -> bool:
    """A steady business, and a payment of a size it handles anyway."""
    scale = max(
        CLEARLY_LARGER * largest_payment_in(past), 0.75 * (typical_month_in(account, t.at) or 0)
    )
    return has_steady_trade(account, t.at) and t.amount <= scale


def _about_the_payer(
    earlier: Sequence[AccountTransfer], payment: AccountTransfer, trade: bool
) -> list[Reason]:
    """Who paid: an honest shop's customer, a regular payer, or a stranger?"""
    found: list[Reason] = []
    refs = [t.ref for t in earlier]
    if trade:
        text = "The account has steady trade of its own, and this payment fits its size."
        found.append(_reason("HONEST_TRADE", text, payment.ref))
    months = months_paid(earlier)
    if months >= REGULAR_MONTHS:
        text = f"The same payer paid this account in {months} earlier months."
        found.append(_reason("REGULAR_PAYER", text, *refs))
    elif earlier:
        found.append(_reason("PAID_BEFORE", "The same payer paid this account before.", *refs))
    elif not trade:
        text = "The payer never sent this account a payment of any size before."
        found.append(_reason("NEVER_PAID_BEFORE", text, payment.ref))
    if any(about_the_same(t.amount, payment.amount, 0.2) for t in earlier):
        text = f"{payment.amount:,} Tk is about what this payer usually sends."
        found.append(_reason("USUAL_AMOUNT", text, *refs))
    return found


def _names_another_source(source: str, payment: AccountTransfer) -> bool:
    """The memo names a source of money, and it is not the one the caller was read to mean."""
    topic = memo_topic(payment.memo)
    return bool(topic) and source in MEMO_TOPICS and not words(payment.memo) & MEMO_TOPICS[source]


def _about_the_words(
    source: str,
    told: frozenset[str],
    past: Sequence[AccountTransfer],
    earlier: Sequence[AccountTransfer],
    payment: AccountTransfer,
) -> list[Reason]:
    """Compare what the caller says with the memo and with how such money came before."""
    found: list[Reason] = []
    topic = memo_topic(payment.memo)
    if source in MEMO_TOPICS and words(payment.memo) & MEMO_TOPICS[source]:
        found.append(
            _reason("WORDS_MATCH_MEMO", "The memo fits what the caller says.", payment.ref)
        )
    elif topic and earlier and (source == "OTHER" or told & MEMO_TOPICS[topic]):
        text = "The memo names a source, and earlier payments of this payer support it."
        found.append(_reason("WORDS_MATCH_MEMO", text, payment.ref))
    elif _names_another_source(source, payment) and months_paid(earlier) < REGULAR_MONTHS:
        text = "The memo speaks of something other than what the caller says."
        found.append(_reason("MEMO_DISAGREES", text, payment.ref))
    if source in REGULAR_INCOME and not earlier:
        text = f"The caller calls it {source.lower()}, but this payer never paid before."
        found.append(_reason("INCOME_UNSUPPORTED", text, payment.ref))
        usual = [t for t in past if t.direction == Direction.IN and memo_topic(t.memo) == source]
        usual = [t for t in usual if t.amount >= material_floor(payment.amount)]
        if usual:
            text = f"Earlier {source.lower()} payments always came from another account."
            found.append(_reason("EMPLOYER_IS_ANOTHER", text, *(t.ref for t in usual)))
    return found


def _about_theft(
    assessment: Assessment | None, reported: Transfer | None, payment: AccountTransfer
) -> list[Reason]:
    """What speaks for theft: a victim's report and our own view of the account."""
    found: list[Reason] = []
    if reported and reported.ref == payment.ref:
        text = "The payer reported this very payment as stolen."
        found.append(_reason("VICTIM_REPORTED", text, payment.ref))
    if assessment:
        code, text = {
            Band.HIGH: ("STRONG_THEFT_SIGNS", "The account shows strong signs of moving theft."),
            Band.MIDDLE: ("SOME_THEFT_SIGNS", "The account shows some signs of moving theft."),
            Band.LOW: ("NO_THEFT_SIGNS", "Apart from the freeze the account looks ordinary."),
        }[assessment.band]
        found.append(_reason(code, text))
    return found


def _about_the_paper(fits: bool | None, payment: AccountTransfer) -> list[Reason]:
    """What the caller's paper adds. Whether the paper is genuine is not ours to check."""
    if fits is None:
        return []
    if fits:
        text = f"The caller's paper names exactly this payment of {payment.amount:,} Tk."
        return [_reason("PAPER_FITS", text, payment.ref)]
    text = "The caller's paper speaks of another amount or another transaction."
    return [_reason("PAPER_DISAGREES", text, payment.ref)]


def could_be_proven(assessment: ReleaseAssessment) -> bool:
    """Is the freeze kept only because nothing shows that the payment is honest?

    Then a paper can change the decision, and it is fair to ask for one before we refuse.
    """
    codes = {r.code for r in assessment.reasons}
    against = codes & {"VICTIM_REPORTED", "STRONG_THEFT_SIGNS", "PAPER_DISAGREES"}
    return assessment.verdict == ReleaseVerdict.REFUSE and bool(codes) and not against


def _unsure(
    account: Account,
    past: Sequence[AccountTransfer],
    source: str,
    verdict: ReleaseVerdict,
    codes: set[str],
) -> tuple[str, ...]:
    """What we could not establish, and what could still change the decision."""
    said: list[str] = []
    if not account.connected:
        said.append("This bank is not connected, so we can't see who paid this account before.")
    elif not past:
        said.append("The account has no earlier activity to compare the story with.")
    if verdict == ReleaseVerdict.REFUSE and "NEVER_PAID_BEFORE" in codes:
        said.append(
            "A first payment can still be honest. A contract, an invoice or a word from the "
            "payer could change this decision."
        )
    if source == "OTHER" and "WORDS_MATCH_MEMO" not in codes:
        said.append("The caller's words name no source that the records could confirm.")
    if verdict == ReleaseVerdict.RELEASE and "VICTIM_REPORTED" in codes:
        said.append("The payer's theft report stays open. It concerns the payer, not this owner.")
    return tuple(said)
