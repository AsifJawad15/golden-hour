"""Score how likely it is that an account is used to move stolen money.

Why an additive scorecard and not a trained model or a language model's verdict:
a bank officer must be able to read each reason, check it in the records and argue with
it. Every point below has a name, a cause and a source, and the points add up to the score.

Why no sign is enough alone: honest people do all of these things (City Notice 3, section
2). The largest sign is worth less than the lowest band that freezes anything.

Why we freeze in the middle band: stolen money often sits for only half an hour. Waiting
can lose it, while a freeze can be undone (City Notice 2, section 3). So the middle band
freezes now, asks, and looks again.

Why some findings protect an account whatever the score says: an honest shop must not be
frozen even if its customer paid with stolen money (City Notice 3, section 3), and a payer
with a past at this account points to a quarrel. Corrections and opinions can't change that.

An account's age is not used. The old manual BC-M03 trusted accounts older than three
years. Circular BC-C08 shows why that failed: a six year old account had been sold.

Sentences never contain an account id, because officers of another bank may read them.
Ids are only in `evidence`, which the portal filters.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cached_property

from app.domain.history import (
    CLEARLY_LARGER,
    DEAL_WORDS,
    before,
    earlier_months,
    has_steady_trade,
    largest_payment_in,
    material,
    material_floor,
    months_paid,
    moves_both_ways,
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
    Direction,
    Hop,
    Reason,
    Transfer,
    UsualActivity,
)

HIGH_FROM = 65  # freeze and confirm
MIDDLE_FROM = 35  # freeze now, because that can be undone, then ask and re-check

POINTS: dict[str, int] = {
    # --- Speaks for theft ---
    # The records support the report: amount, time and no past between the two (NB-M03, 1.4).
    # Together with a first payment it reaches the middle band: CN-02, 3 asks only for a
    # light check before freezing reported money.
    "REPORT_CONFIRMED": 25,
    # Most of the money leaves within the hour (CN-03, 2; BC-C08). The strongest behaviour:
    # honest people rarely empty an account right after a stranger's payment.
    "PASSED_ON_FAST": 20,
    # The money came out of an account we already judged highly suspect (CN-03, 1.2).
    "SENT_BY_SUSPECT": 18,
    # The sender, suspect or not yet sure, spread the stolen money over many accounts.
    "PART_OF_A_SPLIT": 18,
    # A second, independent victim. Two strangers seldom make the same mistake in one night.
    "OTHER_REPORT": 18,
    "OTHER_REPORTS": 25,  # three victims or more
    # Much larger than anything this account received before (all manuals, "ordinary activity").
    "UNUSUAL_FOR_ACCOUNT": 15,
    # Not its largest ever, but only its salary or its own cash was ever this large.
    "UNUSUAL_FROM_A_STRANGER": 8,
    # Above the bank's own guide for this account type. A guide, not proof, so few points.
    "UNUSUAL_FOR_TYPE": 8,
    # Several strangers pay for the first time within days (CN-03, 2; BC-C08: four people).
    "SEVERAL_NEW_PAYERS": 14,
    "TWO_NEW_PAYERS": 6,
    # The sender never paid this account anything that matters before (CN-03, 2; BC-C08).
    "FIRST_PAYMENT": 12,
    # A few cash pairs months ago, then silence: seen in accounts kept ready for one night.
    "HOLLOW_HISTORY": 10,
    # This week brought far more than a normal month (CN-03, 2).
    "MUCH_BUSIER": 8,
    # Receiver and next account share a phone. Alone it means little (BC-C08): families do.
    "SHARED_PHONE": 8,
    # New SIM within a week. Alone it is no sign of fraud (CN-02, 4); BC-C08 had it too.
    "RECENT_SIM_CHANGE": 6,
    # A small share stays behind: the mule's pay (BC-C08: 6%). Normal for agents (DW-M02, 3.3).
    "KEPT_A_CUT": 5,
    # --- Speaks against theft ---
    # Steady trade of its own, and this payment fits its size (CN-03, 3). Protects.
    "HONEST_TRADE": -50,
    # Money in and out every month: an agent's daily work (DW-M02, 3). Protects.
    "GENUINE_AGENT": -40,
    # The same sender paid here before, more than once or for a named deal. Protects.
    "PAID_BEFORE": -40,
    # One earlier payment without a word about it: probably known, possibly a long trick.
    "PAID_ONCE_BEFORE": -30,
    # The same sender pays about the same amount month after month (OH-M05, 2.2). Protects.
    "RECURRING_PAYMENT": -20,
    # Other people paid this account similar amounts before, as with tutors and landlords
    # (BC-M04, 3), and the month is not busier than usual.
    "ORDINARY_FOR_ACCOUNT": -20,
    # Real trade, but the payment is out of its scale or was forwarded whole to a stranger.
    "TRADE_IN_DOUBT": -15,
    # The bank only says that the two dealt before, not how or how much (Skyline).
    "DEALT_BEFORE": -10,
}
STORY_LIMIT = 15  # a language model's opinion can tip a balance but never decide
CORRECTION_STEP = 8  # one officer's correction of a similar case
CORRECTION_LIMIT = 12  # lessons bend the score a little. Records still decide
OPINIONS = frozenset({"STORY", "PAST_CORRECTION"})  # a model's view, and other cases' lessons
ONLY_OPINIONS = (
    "Only the model's opinion and lessons from other cases speak against this freeze. The bank "
    "records have not changed, so it stays until they do or the caller corrects the report."
)
OTHER_VICTIMS = frozenset({"OTHER_REPORT", "OTHER_REPORTS"})
REPORT_CODES = frozenset({"REPORT_CONFIRMED", "REPORT_DOUBTFUL", "STORY"})
DERIVED_CODES = REPORT_CODES | {"PAST_CORRECTION", "PROTECTED"}  # say nothing about behaviour

WITHIN_THE_HOUR = timedelta(hours=1)  # CN-03, 2 and BC-C08
THIS_WEEK = timedelta(days=7)  # BC-C08: four strangers "that week", a SIM three days earlier
MANY_PAYEES = 4  # this many strangers paid within the hour: money is being scattered
MOST_OF_IT = 0.70  # share of the money that must leave to call it passed on
ALL_BUT_A_CUT = 0.85  # a shop that forwards this much to a stranger kept no price for goods
SMALL_CUT = (0.005, 0.15)  # BC-C08 saw 6%
SIMILAR_CASES = 0.5  # share of signs two cases must have in common


@dataclass(frozen=True, slots=True)
class PastCorrection:
    """An officer said an earlier decision was wrong. Shifts similar decisions a little."""

    correction_id: str
    verdict: str  # SHOULD_FREEZE | SHOULD_NOT_FREEZE
    reason: str
    signals: tuple[str, ...]
    case_id: str = ""  # where the officer wrote it, so the portal can link to it


@dataclass(frozen=True, slots=True)
class AccountContext:
    """Everything known around one account that received traced money."""

    now: datetime
    arrivals: tuple[Hop, ...]  # the hops that brought stolen money here
    report_reasons: tuple[Reason, ...] = ()  # from report_check
    story_points: int = 0  # the language model's opinion, -15..15
    story_why: str = ""
    upstream_is_suspect: bool = False  # the account that sent it was scored HIGH
    upstream_scattered: bool = False  # it sent the money on to MANY_PAYEES accounts or more
    other_reports: int = 0  # independent victims who reported this account
    usual_activity: tuple[UsualActivity, ...] = ()  # the bank's guide, by account type
    next_accounts: Mapping[str, Account] = field(default_factory=dict)  # where money went on to
    corrections: tuple[PastCorrection, ...] = ()
    already_held: bool = False  # a freeze of this case holds money here


def assess_account(
    account: Account, history: Sequence[AccountTransfer], context: AccountContext
) -> Assessment:
    """Weigh the evidence for and against, and say what could not be established."""
    if not context.arrivals:
        return Assessment(0, Band.LOW, (), ("No traced money reached this account.",))
    facts = _Facts(account, history, context)

    protections, doubts = _protections(facts)
    reasons = [
        *_from_the_report(facts),
        *_about_the_sender(facts),
        *_about_the_amount(facts),
        *_about_the_flow(facts),
        *_about_the_account(facts),
        *protections,
        *doubts,
    ]
    signs = [r for r in reasons if r.points > 0 and r.code not in REPORT_CODES]
    if len(signs) >= 2:
        reasons += _only_alongside_others(facts)
    protected = any(_protects(r) for r in protections)
    reasons += _from_corrections(reasons, context.corrections, protected, len(signs) >= 2)

    total = sum(r.points for r in reasons)
    if protected and total >= MIDDLE_FROM:
        text = "City Notice 3 protects honest receivers, so the other signs can't freeze this."
        reasons.append(Reason("PROTECTED", MIDDLE_FROM - 1 - total, text))
    score = max(0, min(100, sum(r.points for r in reasons)))
    reasons.sort(key=lambda r: (r.code == "PROTECTED", -abs(r.points)))
    band, unsure = band_for(score), _unsure(facts, reasons)
    facts_alone = score - sum(r.points for r in reasons if r.code in OPINIONS)
    if context.already_held and not protected and score < MIDDLE_FROM <= facts_alone:
        # Nothing about the payment has changed. Giving the money back can't be undone.
        band = Band.MIDDLE
        unsure = (*unsure, ONLY_OPINIONS)
    return Assessment(score, band, tuple(reasons), unsure)


def is_protected(assessment: Assessment) -> bool:
    """Did a finding such as honest trade or earlier payments shield this account?"""
    return any(_protects(r) for r in assessment.reasons)


def band_for(score: int) -> Band:
    """Translate a score into the band that decides what we do."""
    if score >= HIGH_FROM:
        return Band.HIGH
    return Band.MIDDLE if score >= MIDDLE_FROM else Band.LOW


def matching_corrections(
    signals: Sequence[str], corrections: Sequence[PastCorrection]
) -> tuple[PastCorrection, ...]:
    """Corrections of decisions that rested on similar signals.

    Similar means that at least half of all signs seen in either case were seen in both.
    The report and the story don't count: every theft case has them.
    """
    mine = set(signals) - DERIVED_CODES
    found = []
    for correction in corrections:
        theirs = set(correction.signals) - DERIVED_CODES
        if mine & theirs and len(mine & theirs) >= SIMILAR_CASES * len(mine | theirs):
            found.append(correction)
    return tuple(found)


# --- Facts the signs are read from ------------------------------------------------------


class _Facts:
    """The account's history, cut into the past and the days around the theft."""

    def __init__(
        self, account: Account, history: Sequence[AccountTransfer], context: AccountContext
    ) -> None:
        """Sort the transfers once, so that every sign below reads the same facts."""
        self.account = account
        self.context = context
        self.history = list({t.ref: t for t in history}.values())
        self.arrivals = [h.transfer for h in context.arrivals]
        self.first_at = min(t.at for t in self.arrivals)
        self.amount = sum(t.amount for t in self.arrivals)
        self.largest = max(t.amount for t in self.arrivals)
        self.floor = material_floor(self.largest)
        self.direct = min(h.depth for h in context.arrivals) == 1
        self.week_start = self.first_at - THIS_WEEK
        # The days of the theft must not serve as their own yardstick.
        self.past = [t for t in self.history if t.at < self.week_start]
        self.received = material(self.history, Direction.IN, self.floor)
        self.paid_out = material(self.history, Direction.OUT, self.floor)
        self.normal_month = typical_month_in(account, self.first_at)
        self.guide = next(
            (u for u in context.usual_activity if u.account_type == account.type), None
        )

    @cached_property
    def received_this_week(self) -> list[AccountTransfer]:
        """Material money in since a week before the theft, this payment included."""
        return [t for t in self.received if t.at >= self.week_start]

    @cached_property
    def new_payers(self) -> dict[str, AccountTransfer]:
        """Everyone who paid a material amount this week and never did before."""
        known = {party(t) for t in self.received if t.at < self.week_start}
        found: dict[str, AccountTransfer] = {}
        for t in self.received_this_week:
            sender = party(t) or t.ref  # a hidden sender still is somebody
            if sender != CASH and sender not in known and not t.dealt_before:
                found[sender] = t
        return found

    @cached_property
    def sender_paid_before(self) -> list[AccountTransfer]:
        """Earlier material payments, if every sender of the traced money has some."""
        found: list[AccountTransfer] = []
        for arrival in self.arrivals:
            earlier = [
                t
                for t in before(self.received, arrival.at)
                if party(t) == arrival.from_account and arrival.from_account != CASH
            ]
            if not earlier:
                return []
            found += earlier
        return found

    @cached_property
    def dealt_before(self) -> bool | None:
        """What a bank that isn't connected says about the sender. None at connected banks."""
        refs = {t.ref for t in self.arrivals}
        said = [t.dealt_before for t in self.history if t.ref in refs]
        return None if not said or None in said else all(said)

    @cached_property
    def established_payees(self) -> set[str | None]:
        """Accounts it already paid before this week. Paying them again is normal life."""
        return {party(t) for t in self.paid_out if t.at < self.week_start} - {CASH, None}

    @cached_property
    def payouts(self) -> list[tuple[float, tuple[str, ...]]]:
        """The share that left within the hour: of this money, and of other strangers' money.

        The second part matters most in the early minutes: nothing of this payment has
        moved, but the account may have done the same to others already this evening.
        """
        traced = {t.ref for t in self.arrivals}
        others = [t for t in self.new_payers.values() if t.ref not in traced]
        found: list[tuple[float, tuple[str, ...]]] = []
        for payments in (self.arrivals, others):
            left = [t for t in self.paid_out if self._is_onward(t, payments)]
            left += self._scattered(payments)
            if payments and left:
                share = sum(t.amount for t in left) / sum(t.amount for t in payments)
                found.append((min(1.0, share), tuple(t.ref for t in left)))
        return found

    def _scattered(self, payments: Sequence[Transfer | AccountTransfer]) -> list[AccountTransfer]:
        """Small payouts within the hour, if they went to many people it never paid before.

        One small payment is ordinary life and counts nowhere. But a thief can cut the money
        into pieces that are each too small to notice, and only together they show it.
        """
        known = {party(t) for t in self.history if t.at < self.week_start}
        small = [
            t
            for t in self.history
            if t.direction == Direction.OUT
            and t.amount < self.floor
            and party(t) not in known | {CASH, None}
            and self._is_onward(t, payments)
        ]
        return small if len({party(t) for t in small}) >= MANY_PAYEES else []

    @cached_property
    def passed_on(self) -> float:
        """The larger of the two shares. 0 when nothing left within the hour."""
        return max((share for share, _ in self.payouts), default=0.0)

    def _is_onward(
        self, t: AccountTransfer, payments: Sequence[Transfer | AccountTransfer]
    ) -> bool:
        """Did this payout pass strangers' money on, rather than pay for ordinary life?"""
        if t.dealt_before or party(t) in self.established_payees:
            return False  # the usual landlord or supplier
        if self.account.type == "BUSINESS" and self._is_usual_cash(t):
            return False
        return any(p.at <= t.at <= p.at + WITHIN_THE_HOUR for p in payments)

    def _is_usual_cash(self, t: AccountTransfer) -> bool:
        """Shops take their earnings out as cash all the time.

        A bank that isn't connected shows no earlier cash, so the shop gets the benefit of
        the doubt: what we can't see must not count against it.
        """
        if not self.account.connected:
            return party(t) == CASH
        return party(t) == CASH and any(
            party(past) == CASH and past.direction == Direction.OUT and past.amount * 2 >= t.amount
            for past in self.past
        )

    @cached_property
    def fits_its_trade(self) -> bool:
        """The payment is of a size this business or agent handles anyway."""
        usual_largest = self.guide.largest_payment if self.guide else None
        scale = max(
            CLEARLY_LARGER * largest_payment_in(self.past),
            CLEARLY_LARGER * (usual_largest or 0),
            0.75 * (self.normal_month or 0),
        )
        return self.amount <= scale

    @cached_property
    def has_trade(self) -> bool:
        """A business account that really trades, whatever the size of this payment."""
        return self.account.type == "BUSINESS" and has_steady_trade(self.account, self.first_at)

    @cached_property
    def honest_trade(self) -> bool:
        """The protected case: real trade, a fitting size, and the money isn't just forwarded."""
        forwards_everything = self.passed_on >= ALL_BUT_A_CUT
        return self.has_trade and self.fits_its_trade and not forwards_everything

    @cached_property
    def genuine_agent(self) -> bool:
        """The protected case for agents: two-way traffic and a fitting size."""
        working = self.account.type == "AGENT" and moves_both_ways(self.account, self.first_at)
        return working and self.fits_its_trade


def _reason(code: str, text: str, evidence: Sequence[str] = ()) -> Reason:
    """A reason with its points from the table, so text and score can't drift apart."""
    return Reason(code, POINTS[code], text, tuple(evidence))


# --- Signs for theft --------------------------------------------------------------------


def _from_the_report(facts: _Facts) -> list[Reason]:
    """The report and the story prove that money was stolen, not that a later receiver knew.

    So they count in full for the account the victim paid, and half further down the chain.
    """
    context, share = facts.context, 1 if facts.direct else 2
    found: list[Reason] = []
    limit = POINTS["REPORT_CONFIRMED"]
    points = max(-limit, min(limit, sum(r.points for r in context.report_reasons)))
    if points:
        code = "REPORT_CONFIRMED" if points > 0 else "REPORT_DOUBTFUL"
        text = " ".join(r.text for r in context.report_reasons)
        refs = dict.fromkeys(ref for r in context.report_reasons for ref in r.evidence)
        found.append(Reason(code, points // share if points > 0 else points, text, tuple(refs)))
    story = max(-STORY_LIMIT, min(STORY_LIMIT, context.story_points))
    if story:
        found.append(Reason("STORY", int(story / share), context.story_why or "The story."))
    if context.other_reports:
        several = context.other_reports > 1
        code = "OTHER_REPORTS" if several else "OTHER_REPORT"
        who = f"{context.other_reports} other victims" if several else "Another victim"
        found.append(_reason(code, f"{who} reported the same account independently."))
    return found


def _about_the_sender(facts: _Facts) -> list[Reason]:
    """Strangers are normal for a shop or an agent, so there these signs don't count."""
    found: list[Reason] = []
    refs = [t.ref for t in facts.arrivals]
    if facts.context.upstream_is_suspect:
        text = "The money came from an account that is itself highly suspect."
        found.append(_reason("SENT_BY_SUSPECT", text, refs))
    elif facts.context.upstream_scattered:
        text = "The sender spread the stolen money over many accounts. This is one of them."
        found.append(_reason("PART_OF_A_SPLIT", text, refs))
    if facts.honest_trade or facts.genuine_agent:
        return found
    hidden = not facts.account.connected and facts.dealt_before is None
    if not facts.sender_paid_before and not facts.dealt_before and not hidden:
        text = "The sender never made a payment of any size to this account before."
        found.append(_reason("FIRST_PAYMENT", text, refs))
    strangers = facts.new_payers
    if len(strangers) >= 2:
        code = "SEVERAL_NEW_PAYERS" if len(strangers) >= 3 else "TWO_NEW_PAYERS"
        text = f"{len(strangers)} people paid this account for the first time within days."
        found.append(_reason(code, text, [t.ref for t in strangers.values()]))
    return found


def _about_the_amount(facts: _Facts) -> list[Reason]:
    """Is the payment large for this account, and for its type?"""
    found: list[Reason] = []
    refs = [t.ref for t in facts.arrivals]
    amount = f"{facts.largest:,} Tk"
    earlier_largest = largest_payment_in(facts.past)
    if facts.past:
        if facts.largest >= CLEARLY_LARGER * earlier_largest:
            text = f"{amount} is far above its largest earlier payment ({earlier_largest:,} Tk)."
            found.append(_reason("UNUSUAL_FOR_ACCOUNT", text, refs))
        elif not facts.honest_trade and facts.largest >= CLEARLY_LARGER * max(
            _largest_from_others(facts), facts.floor
        ):
            text = f"So far only its regular sources paid it anything close to {amount}."
            found.append(_reason("UNUSUAL_FROM_A_STRANGER", text, refs))
    elif facts.normal_month and facts.largest >= facts.normal_month:
        text = f"{amount} at once is more than it receives in a normal month."
        found.append(_reason("UNUSUAL_FOR_ACCOUNT", text, refs))

    guide = facts.guide
    if guide and guide.largest_payment and facts.largest > guide.largest_payment:
        text = (
            f"The bank's guide expects payments up to {guide.largest_payment:,} Tk "
            f"for a {facts.account.type.lower()} account."
        )
        found.append(_reason("UNUSUAL_FOR_TYPE", text, refs))
    return found


def _largest_from_others(facts: _Facts) -> int:
    """Largest earlier payment apart from salary-like sources and the owner's own cash."""
    past = material(facts.past, Direction.IN, facts.floor)
    regular = {
        sender
        for sender in {party(t) for t in past}
        if months_paid(t for t in past if party(t) == sender) >= 2
    }
    return max((t.amount for t in past if party(t) not in regular | {CASH}), default=0)


def _about_the_flow(facts: _Facts) -> list[Reason]:
    """Does money run through this account instead of staying?"""
    found: list[Reason] = []
    fast = [p for p in facts.payouts if p[0] >= MOST_OF_IT and not facts.genuine_agent]
    if fast:
        share, refs = max(fast)
        text = f"{share:.0%} of strangers' money left this account again within an hour."
        found.append(_reason("PASSED_ON_FAST", text, refs))
    with_cut = [p for p in fast if SMALL_CUT[0] <= 1 - p[0] <= SMALL_CUT[1]]
    if with_cut:
        share, refs = with_cut[0]
        text = f"{1 - share:.0%} stayed behind, like a payment for the service."
        found.append(_reason("KEPT_A_CUT", text, refs))
    week = sum(t.amount for t in facts.received_this_week)
    normal = facts.normal_month
    if normal and len(facts.received_this_week) >= 2 and week >= CLEARLY_LARGER * normal:
        text = f"It received {week:,} Tk within days. A normal month brings {normal:,} Tk."
        found.append(_reason("MUCH_BUSIER", text, [t.ref for t in facts.received_this_week]))
    return found


def _about_the_account(facts: _Facts) -> list[Reason]:
    """A history that was made rather than lived: a few cash pairs, then months of silence.

    The opening date is only used to know that the silence is real. A new account has no
    past to judge, and that is not held against it.
    """
    active = earlier_months(facts.account, facts.first_at)
    existed = (facts.first_at.date() - facts.account.opened).days >= 180
    dealt_with_people = any(party(t) != CASH and t.amount >= facts.floor for t in facts.past)
    few = len(active) <= 3 and sum(m.count for m in active) <= 8
    if active and existed and few and not dealt_with_people:
        text = "Its past half year holds only a few movements and no dealings with people."
        return [_reason("HOLLOW_HISTORY", text)]
    return []


def _only_alongside_others(facts: _Facts) -> list[Reason]:
    """Signs that mean nothing alone (CN-02, 4 and BC-C08) and are added to two others."""
    account, found = facts.account, []
    changed = account.sim_changed
    if changed and timedelta(0) <= facts.context.now - changed <= THIS_WEEK:
        text = "The phone's SIM was changed a few days ago, next to the other signs."
        found.append(_reason("RECENT_SIM_CHANGE", text))
    phone = account.phone_fingerprint
    if phone and any(
        other.phone_fingerprint == phone and other.account_id != account.account_id
        for other in facts.context.next_accounts.values()
    ):
        text = "The money went on to an account registered to the same phone."
        found.append(_reason("SHARED_PHONE", text))
    return found


# --- Signs against theft ----------------------------------------------------------------


def _protects(reason: Reason) -> bool:
    """Findings that forbid a freeze, whatever else was seen."""
    return reason.code in {"HONEST_TRADE", "GENUINE_AGENT", "PAID_BEFORE", "RECURRING_PAYMENT"}


def _protections(facts: _Facts) -> tuple[list[Reason], list[Reason]]:
    """Findings that forbid a freeze, and weaker ones that only speak against it."""
    return [*_from_trade(facts), *_from_the_past(facts)], [*_weaker_doubts(facts)]


def _from_trade(facts: _Facts) -> list[Reason]:
    """Shops and agents receive strangers' money for a living."""
    if facts.honest_trade:
        text = "A business with steady trade of its own, and this payment fits its usual size."
        return [_reason("HONEST_TRADE", text)]
    if facts.genuine_agent:
        text = "An agent with money moving both ways every month. Strangers are its daily work."
        return [_reason("GENUINE_AGENT", text)]
    return []


def _from_the_past(facts: _Facts) -> list[Reason]:
    """A past between sender and receiver. Between two suspects it protects nobody."""
    earlier, found = facts.sender_paid_before, []
    suspect = facts.context.upstream_is_suspect
    refs = [t.ref for t in earlier]
    days = {t.at.date() for t in earlier}
    named_deal = any(words(t.memo) & DEAL_WORDS for t in earlier)
    if not suspect and (len(days) >= 2 or named_deal):
        text = f"The same sender paid this account before, on {len(days)} earlier day(s)."
        found.append(_reason("PAID_BEFORE", text, refs))
    alike = [t for t in earlier if abs(t.amount - facts.largest) <= 0.3 * facts.largest]
    if months_paid(alike) >= (3 if suspect else 2):
        text = f"The same sender paid a similar amount in {months_paid(alike)} earlier months."
        found.append(_reason("RECURRING_PAYMENT", text, [t.ref for t in alike]))
    return found


def _weaker_doubts(facts: _Facts) -> list[Reason]:
    """Findings that lower the score but leave the decision open."""
    found: list[Reason] = []
    earlier = facts.sender_paid_before
    if earlier and not facts.context.upstream_is_suspect and not _from_the_past(facts):
        text = "The same sender made one larger payment to this account before."
        found.append(_reason("PAID_ONCE_BEFORE", text, [t.ref for t in earlier]))
    if facts.dealt_before and not earlier:
        text = "The bank says these two accounts dealt with each other before."
        found.append(_reason("DEALT_BEFORE", text))
    out_of_scale_and_gone = not facts.fits_its_trade and facts.passed_on >= MOST_OF_IT
    if facts.has_trade and not facts.honest_trade and not out_of_scale_and_gone:
        text = "The business has real trade of its own, though this payment doesn't look like it."
        found.append(_reason("TRADE_IN_DOUBT", text))
    if not facts.has_trade and _is_ordinary(facts):
        text = "Other people paid this account similar amounts before, and it is no busier now."
        found.append(_reason("ORDINARY_FOR_ACCOUNT", text))
    return found


def _is_ordinary(facts: _Facts) -> bool:
    """Similar sums from at least two other people before, in a week of normal size."""
    payers = {
        party(t)
        for t in facts.past
        if t.direction == Direction.IN and t.amount >= 0.7 * facts.largest
    } - {CASH, None}
    week = sum(t.amount for t in facts.received_this_week)
    calm = facts.normal_month is not None and week <= CLEARLY_LARGER * facts.normal_month
    return len(payers) >= 2 and calm and facts.passed_on < MOST_OF_IT


# --- What officers taught us ------------------------------------------------------------


def _from_corrections(
    reasons: Sequence[Reason],
    corrections: Sequence[PastCorrection],
    protected: bool,
    enough_signs: bool,
) -> list[Reason]:
    """A lesson bends the score by a few points. It is named, so an officer can follow it.

    It can't undo a protection, and it can't create suspicion where the records show none.
    """
    similar = matching_corrections([r.code for r in reasons], corrections)
    if protected or not enough_signs:
        similar = tuple(c for c in similar if c.verdict == "SHOULD_NOT_FREEZE")
    shift = sum(
        CORRECTION_STEP if c.verdict == "SHOULD_FREEZE" else -CORRECTION_STEP for c in similar
    )
    shift = max(-CORRECTION_LIMIT, min(CORRECTION_LIMIT, shift))
    if not shift:
        return []
    # The officer's own words stay in the correction: another bank may read this sentence.
    lesson = "should have been frozen" if shift > 0 else "was frozen wrongly"
    text = f"Officers said that an account with similar signs {lesson}."
    return [Reason("PAST_CORRECTION", shift, text, tuple(c.correction_id for c in similar))]


# --- Honest limits ----------------------------------------------------------------------


def _unsure(facts: _Facts, reasons: Sequence[Reason]) -> tuple[str, ...]:
    """What we could not establish, in words an officer can act on."""
    codes = {r.code for r in reasons}
    said: list[str] = []
    if not facts.account.connected:
        said.append(
            "This bank is not connected. We see monthly totals and tonight's transfers, "
            "but not the owner, the phone or earlier payments."
        )
    elif not facts.past:
        said.append("The account has no earlier activity, so we can't tell what is normal for it.")
    if facts.dealt_before and not facts.sender_paid_before:
        said.append("The two accounts dealt before, but the bank doesn't say how or how much.")
    if not any(t.at >= facts.first_at for t in facts.paid_out):
        said.append(
            "Nothing of size has left the account yet. That could still change the picture."
        )
    if "TRADE_IN_DOUBT" in codes and not facts.fits_its_trade:
        said.append("The payment is larger than its usual trade. The owner may have a good reason.")
    if "PAID_ONCE_BEFORE" in codes:
        said.append("One earlier payment can mean an acquaintance, or an earlier step of a trick.")
    if "REPORT_DOUBTFUL" in codes:
        said.append("The records don't support the report well.")
    if not facts.direct:
        said.append("The victim didn't pay this account directly. Its owner may know nothing.")
    return tuple(said)
