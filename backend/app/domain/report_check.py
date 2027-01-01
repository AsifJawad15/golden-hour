"""Compare what a caller reports with what the bank records say.

A caller's words are a claim, never a fact. They help us find the payment; after that the
records decide about amount, time and recipient (NB-M03, 1.4). Three questions, in order:

1. Which payment is meant?            find_disputed_transfer
2. Is it part of a larger theft?      find_related_payments
3. Do the records support the story?  check_report

Most false alarms are not lies but quarrels: a deal went wrong and the payer calls it a
theft. The sign is the past, because payer and payee already did business together.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import combinations

from app.domain.history import (
    DEAL_WORDS,
    MATERIAL_TAKA,
    PURCHASE_WORDS,
    about_the_same,
    before,
    material,
    material_floor,
    months_paid,
    party,
    words,
)
from app.domain.models import (
    CASH,
    Account,
    AccountTransfer,
    Caller,
    CallerInfo,
    Claim,
    Direction,
    Intent,
    Reason,
    StoryType,
    Transfer,
)

RECENT = timedelta(days=3)  # how far back a reported payment may lie, if it isn't named
ONE_THEFT = timedelta(minutes=30)  # a thief empties an account in one go
TIME_TOLERANCE = 45  # minutes: people remember the time of a shock only roughly
MAX_RELATED = 8  # more candidates than this would make every total fit by chance
SAME_EVENT_FACTOR = 4  # a claim four times off describes another payment
CONFIDENT_READING = 0.6  # below this the reader's word alone must not silence a victim

# Points a report carries into the account's score (signals.py caps the sum).
POINTS = {
    "RECORD_CONFIRMS": 20,  # the payment exists and the amount agrees
    "RECORD_FOUND": 15,  # the payment exists; the caller gave no amount to compare
    "AMOUNT_DIFFERS": 12,  # it exists, the caller is wrong about the amount (NB-M03, 1.4)
    "OWNER_REPORTS": 5,  # the bank login proves that the money was the caller's own
    "REPORTED_FOR_OTHER": -5,  # allowed (CN-02, 2.2), but second-hand
    "MEMO_NAMES_GOODS": -8,  # "I didn't pay" doesn't fit a memo that names a purchase
    "PAID_ONCE_BEFORE": -10,  # a long confidence trick, or a private matter
    "DEALT_BEFORE": -40,  # payer and payee have a past: a quarrel, not a theft
    "QUARREL_OVER_GOODS": -40,  # the claim itself is about goods
    "DIFFERENT_EVENT": -40,  # the record and the claim don't describe the same payment
    "NOT_A_LOSS": -40,  # the caller received this money
}
# Any one of these means that the records tell another story, so nothing is frozen.
BLOCKING = frozenset({"DEALT_BEFORE", "QUARREL_OVER_GOODS", "DIFFERENT_EVENT", "NOT_A_LOSS"})


@dataclass(frozen=True, slots=True)
class DisputedPick:
    """Which transfer the caller means. `ref` is None when the records don't settle it."""

    ref: str | None
    why: str
    candidates: tuple[str, ...] = ()
    ask: CallerInfo | None = None  # the one thing that would settle it


@dataclass(frozen=True, slots=True)
class ReportCheck:
    """`actionable` means the report is true enough to look for stolen money."""

    actionable: bool
    caller_owns_account: bool
    reasons: tuple[Reason, ...]
    unsure: tuple[str, ...] = ()


# --- 1. Which payment is meant? ---------------------------------------------------------


def find_disputed_transfer(
    claim: Claim,
    named_ref: str | None,
    caller_histories: Mapping[str, Sequence[AccountTransfer]],
    file_refs: Sequence[str] = (),
    file_amounts: Sequence[int] = (),
) -> DisputedPick:
    """Use the named transfer, else the one recent payment that fits the claim and files.

    A named transfer outside the caller's own accounts is accepted, because anyone may
    report a theft from someone else's account (CN-02, 2.2).
    """
    amounts = (*claim.amounts, *file_amounts)
    rows = {t.ref: t for history in caller_histories.values() for t in history}
    described = _payments_that_fit(claim, amounts, caller_histories)

    named = [named_ref] if named_ref else [*claim.transfer_refs, *file_refs]
    for ref in dict.fromkeys(named):
        seen = rows.get(ref)
        if seen is None:
            return DisputedPick(ref, "Named in the report. It is not in the caller's accounts.")
        fits = seen.direction == Direction.OUT and (not amounts or seen in described)
        if fits:
            return DisputedPick(ref, "Named in the report, and the record fits.")
    if len(described) == 1 and amounts:
        why = "The one recent payment that fits the amount."
        if named:
            why = "The named payment doesn't fit the story, but this one does."
        return DisputedPick(described[0].ref, why, tuple(dict.fromkeys(named)))
    outgoing = [ref for ref in named if rows[ref].direction == Direction.OUT]
    if outgoing:
        return DisputedPick(outgoing[0], "Named in the report. The record decides the amount.")
    return _pick_or_ask(claim, amounts, described)


def _pick_or_ask(
    claim: Claim, amounts: Sequence[int], described: Sequence[AccountTransfer]
) -> DisputedPick:
    """Without a usable name, take the only fitting payment or ask one question."""
    refs = tuple(t.ref for t in described)
    if len(described) == 1:
        return DisputedPick(refs[0], "The only recent large payment to somebody new.")
    if len(described) > 1:
        payees = {party(t) for t in described}
        tell_apart = len(payees) > 1 and not claim.recipient
        ask = CallerInfo.RECIPIENT if tell_apart else CallerInfo.TRANSACTION_ID
        return DisputedPick(None, f"{len(refs)} recent payments fit the story.", refs, ask)
    if amounts:
        why = "No recent payment in the caller's accounts has this amount."
        return DisputedPick(None, why, ask=CallerInfo.TRANSACTION_ID)
    why = "The report names no payment, and no recent one stands out."
    return DisputedPick(None, why, ask=CallerInfo.AMOUNT_AND_TIME)


def _payments_that_fit(
    claim: Claim,
    amounts: Sequence[int],
    histories: Mapping[str, Sequence[AccountTransfer]],
) -> list[AccountTransfer]:
    """Recent payments that fit the story, narrowed step by step while more than one fits."""
    floor = material_floor(max(amounts)) if amounts else MATERIAL_TAKA
    newest = max((t.at for h in histories.values() for t in h), default=None)
    fitting: list[AccountTransfer] = []
    for history in histories.values():
        recent = [t for t in material(history, Direction.OUT, floor) if t.at >= newest - RECENT]
        if amounts:
            fitting += [t for t in recent if _fits_amount(t, claim, amounts, history)]
        else:
            fitting += [t for t in recent if party(t) != CASH and _is_new_payee(t, history)]
    for narrower in (
        lambda t: t.amount in amounts,
        lambda t: party(t) != CASH,
        lambda t: party(t) in claim.account_ids,
        lambda t: _minutes_apart(claim.claimed_time, t.at) <= TIME_TOLERANCE,
    ):
        if len(fitting) > 1:
            fitting = [t for t in fitting if narrower(t)] or fitting
    return _first_of_one_theft(fitting, claim, amounts)


def _fits_amount(
    t: AccountTransfer, claim: Claim, amounts: Sequence[int], history: Sequence[AccountTransfer]
) -> bool:
    """The payment itself has the amount, or it opens a series that adds up to it."""
    if any(about_the_same(t.amount, amount) for amount in amounts):
        return True
    series = _related(t, claim, history)
    return bool(series) and about_the_same(t.amount + sum(r.amount for r in series), max(amounts))


def _first_of_one_theft(
    fitting: list[AccountTransfer], claim: Claim, amounts: Sequence[int]
) -> list[AccountTransfer]:
    """Payments minutes apart that together make the stated total are one theft."""
    if len(fitting) > 1 and amounts:
        first = min(fitting, key=lambda t: (t.at, t.ref))
        together = all(t.at - first.at <= ONE_THEFT for t in fitting)
        total = about_the_same(sum(t.amount for t in fitting), max(amounts))
        if together and (total or claim.several_payments):
            return [first]
    return fitting


def _minutes_apart(claimed: str | None, actual: datetime) -> int:
    """Distance on a twelve-hour dial, because people seldom say morning or evening."""
    spoken = (claimed or "").translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
    found = re.search(r"(\d{1,2})[:.](\d{2})", spoken) or re.search(r"\b(\d{1,2})()\b", spoken)
    if not found:
        return 12 * 60
    half_day = 12 * 60
    said = (int(found[1]) * 60 + int(found[2] or 0)) % half_day
    apart = abs(said - (actual.hour * 60 + actual.minute) % half_day)
    return min(apart, half_day - apart)


# --- 2. Other payments of the same theft ------------------------------------------------


def find_related_payments(
    disputed: Transfer, claim: Claim, payer_history: Sequence[AccountTransfer]
) -> tuple[str, ...]:
    """Other payments that belong to the same theft as `disputed`.

    A thief who gets into an account often empties it in several payments, and the victim
    names only one. A payment belongs when it is large, left within half an hour and went
    to an account the payer never dealt with. The stated total has the last word: if the
    disputed payment already covers it, timing alone proves nothing.
    """
    return tuple(t.ref for t in _related(disputed, claim, payer_history))


def _related(
    disputed: Transfer | AccountTransfer, claim: Claim, history: Sequence[AccountTransfer]
) -> list[AccountTransfer]:
    """The rows behind `find_related_payments`, oldest first."""
    nearby = [
        t
        for t in material(history, Direction.OUT, material_floor(disputed.amount))
        if t.ref != disputed.ref
        and abs(t.at - disputed.at) <= ONE_THEFT
        and party(t) != CASH
        and _is_new_payee(t, history)
    ]
    nearby = sorted({t.ref: t for t in nearby}.values(), key=lambda t: abs(t.at - disputed.at))
    nearby = sorted(nearby[:MAX_RELATED], key=lambda t: (t.at, t.ref))

    stated = max(claim.amounts, default=0)
    covered = about_the_same(stated, disputed.amount) or stated < disputed.amount
    if stated and not covered:
        exact = _adding_up_to(stated - disputed.amount, nearby)
        if exact:
            return exact
    if stated and covered and not claim.several_payments:
        return []
    return [t for t in nearby if not words(t.memo) & PURCHASE_WORDS or t.amount in claim.amounts]


def _adding_up_to(missing: int, payments: Sequence[AccountTransfer]) -> list[AccountTransfer]:
    """The smallest group of payments that fills the gap between record and claim."""
    for size in range(1, len(payments) + 1):
        for group in combinations(payments, size):
            if about_the_same(sum(t.amount for t in group), missing):
                return list(group)
    return []


def _is_new_payee(t: AccountTransfer, history: Sequence[AccountTransfer]) -> bool:
    """No dealings at all before, not even small ones: a known shop is never swept in."""
    if t.dealt_before is not None:
        return not t.dealt_before
    other = party(t)
    return other is not None and all(party(past) != other for past in before(history, t.at))


# --- 3. Do the records support the story? -----------------------------------------------


def check_report(
    caller: Caller,
    claim: Claim,
    disputed: Transfer,
    payer_account: Account | None,
    payer_history: Sequence[AccountTransfer],
) -> ReportCheck:
    """Does the record support the story? City Notice 2 lets anyone report a theft.

    Not owning the account lowers the weight and limits what we may say, but it never
    stops us: a family member often calls first, and waiting can lose the money.
    """
    owns = disputed.from_account in caller.accounts or (
        payer_account is not None and payer_account.customer_id == caller.customer_id
    )
    unsure: list[str] = []
    reasons = [_compare_amounts(claim, disputed, payer_history)]
    if owns:
        reasons.append(_reason("OWNER_REPORTS", "The caller owns the account that paid."))
    else:
        reasons.append(
            _reason("REPORTED_FOR_OTHER", "The caller reports for somebody else's account.")
        )
        unsure.append("The owner of the account has not confirmed the report yet.")

    if disputed.to_account in caller.accounts:
        reasons.append(_reason("NOT_A_LOSS", "This payment went to the caller's own account."))
    past = _past_dealings(claim, disputed, payer_history)
    if past:
        reasons.append(past)
        if past.code == "PAID_ONCE_BEFORE":
            unsure.append("The payer paid this account once before. It may be a private matter.")
    if claim.story == StoryType.UNAUTHORIZED and words(disputed.memo) & PURCHASE_WORDS:
        text = "The payment's memo names goods or a deal, yet the caller says they didn't pay."
        reasons.append(_reason("MEMO_NAMES_GOODS", text, disputed.ref))
    if claim.intent == Intent.COMMERCIAL_DISPUTE or claim.story == StoryType.NOT_THEFT:
        if claim.confidence >= CONFIDENT_READING:
            text = "The report describes a quarrel over goods or a debt, not a theft."
            reasons.append(_reason("QUARREL_OVER_GOODS", text))
        else:
            unsure.append("The message may describe a quarrel over goods rather than a theft.")

    actionable = not BLOCKING & {r.code for r in reasons}
    return ReportCheck(actionable, owns, tuple(reasons), tuple(unsure))


def _reason(code: str, text: str, *evidence: str) -> Reason:
    """A reason with its points from the table, so text and score can't drift apart."""
    return Reason(code, POINTS[code], text, evidence)


def _compare_amounts(
    claim: Claim, disputed: Transfer, history: Sequence[AccountTransfer]
) -> Reason:
    """Does the recorded amount agree with the claim, alone or as part of a total?"""
    actual = f"{disputed.amount:,} Tk"
    if not claim.amounts:
        return _reason(
            "RECORD_FOUND", f"The bank records show this {actual} payment.", disputed.ref
        )
    total = disputed.amount + sum(t.amount for t in _related(disputed, claim, history))
    if any(about_the_same(a, b) for a in claim.amounts for b in (disputed.amount, total)):
        text = f"The bank records show the payment of {actual} as reported."
        return _reason("RECORD_CONFIRMS", text, disputed.ref)
    recorded = total if claim.several_payments else disputed.amount
    nearest = min(claim.amounts, key=lambda amount: abs(amount - recorded))
    low, high = sorted((nearest, recorded))
    if high > SAME_EVENT_FACTOR * max(low, 1):
        text = f"The caller speaks of {nearest:,} Tk, but this payment was {actual}."
        return _reason("DIFFERENT_EVENT", text, disputed.ref)
    text = f"The caller said {nearest:,} Tk. The records say {actual}, and the records count."
    return _reason("AMOUNT_DIFFERS", text, disputed.ref)


def _past_dealings(
    claim: Claim, disputed: Transfer, history: Sequence[AccountTransfer]
) -> Reason | None:
    """Did payer and payee do business before this evening?

    Small change between neighbours doesn't count, and neither does money sent earlier the
    same evening: that is usually the first part of the same theft.
    """
    past = [
        t
        for t in before(history, disputed.at)
        if party(t) == disputed.to_account and disputed.to_account != CASH
    ]
    floor = material_floor(disputed.amount)
    large = [t for t in past if t.amount >= floor]
    deals = [t for t in past if t.amount >= floor // 2 and words(t.memo) & DEAL_WORDS]
    if not large and not deals:
        return None
    evidence = tuple(t.ref for t in {t.ref: t for t in (*large, *deals)}.values())
    one_silent_payment = len(large) == 1 and not deals and not words(disputed.memo) & DEAL_WORDS
    if one_silent_payment and claim.story == StoryType.DECEIVED:
        text = "The payer sent this account one larger payment before."
        return _reason("PAID_ONCE_BEFORE", text, *evidence)
    times = f"{len(evidence)} earlier payment{'s' if len(evidence) > 1 else ''}"
    about = " with memos about a deal" if deals else ""
    span = f" in {months_paid(large)} months" if months_paid(large) > 1 else ""
    text = f"The payer and this account already did business: {times}{span}{about}."
    return _reason("DEALT_BEFORE", text, *evidence)
