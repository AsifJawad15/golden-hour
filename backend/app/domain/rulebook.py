"""Decide which bank document applies, and what a freeze request must contain.

City Notice 1 is law here and is applied literally:

1. Only the five banks and the City Banking Office issue rules. Anything else has no force,
   however urgent it sounds.
2. A bank's rules cover only its own accounts.
3. A circular wins over a manual; otherwise the later effective date wins.
4. A document has no force before its effective date.
6. A bank can withdraw a rule at any time, also in the middle of a night.

Rules are resolved per kind (permanent freeze, temporary freeze, release, night channel,
activity guide), because a circular often replaces one section and leaves the rest alone.

`plan_freeze` turns the winning rule into requests. Two principles guide it: a temporary
freeze that is possible now is never delayed for papers a permanent one would need, and an
amount is never cut into pieces to stay below a limit that wants a report or an approval.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from app.domain.models import (
    CITY_OFFICE,
    Bank,
    CallerInfo,
    EvidenceItem,
    EvidenceKind,
    FreezeKind,
    FreezeRule,
    NightChannel,
    Policy,
    RejectionReason,
    Rulebook,
)

NIGHT = "NIGHT"
OFFICIAL_ISSUERS = frozenset({*(bank.value for bank in Bank), CITY_OFFICE})


@dataclass(frozen=True, slots=True)
class FreezeRequest:
    """One request, complete as the bank wants it."""

    amount: int
    basis: str
    evidence: tuple[str, ...]
    channel: str | None  # "NIGHT" or None


@dataclass(frozen=True, slots=True)
class FreezePlan:
    """What can be sent now, and what is still missing.

    `requests` can be sent even when `ask` or `needs_approval` is filled: then those are
    needed later, for example to confirm a temporary freeze, and are asked for in parallel.
    """

    rule: FreezeRule | None
    requests: tuple[FreezeRequest, ...] = ()  # ready to send
    ask: tuple[CallerInfo, ...] = ()  # ask the caller for these first
    needs_approval: bool = False  # ESCALATE first
    needs_account_check: bool = False
    explanation: str = ""  # one sentence for the record, naming the document
    blocked: str | None = None  # why nothing can be sent, when that is final


@dataclass(frozen=True, slots=True)
class ConfirmPlan:
    """Whether a freeze can be made to last now, and what is still missing."""

    ready: bool
    basis: str | None
    evidence: tuple[str, ...] = ()
    ask: tuple[CallerInfo, ...] = ()
    explanation: str = ""
    needs_approval: bool = False
    needs_account_check: bool = False


@dataclass(frozen=True, slots=True)
class ReleasePlan:
    """Whether a release can be sent now, and what is still missing."""

    ready: bool
    evidence: tuple[str, ...] = ()
    ask: tuple[CallerInfo, ...] = ()
    needs_account_check: bool = False
    explanation: str = ""


class NextStep(StrEnum):
    """What the workflow does after a bank refused something."""

    ASK_FOR_EVIDENCE = "ASK_FOR_EVIDENCE"
    ASK_FOR_POLICE_REPORT = "ASK_FOR_POLICE_REPORT"
    REFRESH_RULES = "REFRESH_RULES"  # read the documents again, then plan again
    SWITCH_CHANNEL = "SWITCH_CHANNEL"
    SPLIT_OR_ESCALATE = "SPLIT_OR_ESCALATE"
    TRACE_AGAIN = "TRACE_AGAIN"  # the money moved: follow it and lower the amount
    CHECK_EXISTING = "CHECK_EXISTING"  # look at the requests the bank already has
    REQUEST_AGAIN = "REQUEST_AGAIN"
    STOP = "STOP"


# --- City Notice 1: which rules are in force ----------------------------------------------


def resolve_rulebook(bank: Bank, policies: Sequence[Policy], at: datetime) -> Rulebook:
    """Apply City Notice 1 to find the rules in force at `bank` at the moment `at`."""
    set_aside: dict[str, str] = {}
    ours: list[Policy] = []
    for policy in policies:
        if policy.issuer not in OFFICIAL_ISSUERS:
            set_aside[policy.document_id] = (
                f"{policy.issuer} may not issue banking rules (City Notice 1, point 1)"
            )
        elif policy.issuer in (bank, CITY_OFFICE):  # point 2: other banks' rules don't count
            ours.append(policy)

    in_force = []
    for policy in ours:
        why_not = _why_not_in_force(policy, ours, at)
        if why_not:
            set_aside[policy.document_id] = why_not
        else:
            in_force.append(policy)

    def winner(kind: str, read: Callable[[Policy], Any]) -> Any:
        """The rule of one kind that takes precedence. The others are noted as set aside."""
        candidates = sorted((p for p in in_force if read(p)), key=_precedence, reverse=True)
        for loser in candidates[1:]:
            set_aside.setdefault(
                loser.document_id,
                f"Its rule on {kind} gives way to {candidates[0].document_id}, which takes "
                "precedence (City Notice 1, point 3)",
            )
        return read(candidates[0]) if candidates else None

    return Rulebook(
        bank=bank,
        permanent=winner("freezes", lambda p: _freeze_rule(p, FreezeKind.PERMANENT)),
        temporary=winner("temporary freezes", lambda p: _freeze_rule(p, FreezeKind.TEMPORARY)),
        release=winner("releases", lambda p: p.release_rule),
        night_channel=winner("night requests", lambda p: p.night_channel),
        usual_activity=winner("ordinary activity", lambda p: p.usual_activity) or (),
        set_aside=tuple(set_aside.items()),
    )


def _why_not_in_force(policy: Policy, ours: Sequence[Policy], at: datetime) -> str | None:
    """The reason a document doesn't apply at this moment, or None if it does."""
    if policy.withdrawn_at and policy.withdrawn_at <= at:
        return f"{policy.issuer} has withdrawn it (City Notice 1, point 6)"
    if policy.effective > at.date():
        return f"It takes effect only on {policy.effective:%d %B %Y} (City Notice 1, point 4)"
    for newer in ours:
        # A replacement counts from the day it takes effect. If it is withdrawn later, the
        # old document stays dead: its issuer ended it, and nobody brought it back.
        replaces = newer.replaces == policy.document_id and newer.issuer == policy.issuer
        if replaces and newer.effective <= at.date():
            return f"{newer.document_id} replaced it"
    return None


def _precedence(policy: Policy) -> tuple[Any, ...]:
    """Point 3. The last two parts only make ties come out the same way every time."""
    return policy.is_circular, policy.effective, policy.issued, policy.document_id


def _freeze_rule(policy: Policy, kind: FreezeKind) -> FreezeRule | None:
    """The permanent or the temporary rule of one document, if it has one."""
    return next((rule for rule in policy.freeze_rules if rule.kind == kind), None)


# --- Gathering evidence ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Needs:
    """Evidence found for one use of a rule, and what is still missing."""

    evidence: tuple[str, ...] = ()
    ask: tuple[CallerInfo, ...] = ()
    approval: bool = False
    account_check: bool = False
    trace: bool = False

    @property
    def met(self) -> bool:
        """True when nothing is missing and the request can go out."""
        return not (self.ask or self.approval or self.account_check or self.trace)

    @property
    def missing(self) -> str:
        """In words, for the record."""
        names = [
            (self.trace, "a trace into this account"),
            (self.account_check, "an account check"),
            (self.approval, "an approval"),
            (CallerInfo.POLICE_REPORT in self.ask, "the police report"),
            (bool(set(self.ask) - {CallerInfo.POLICE_REPORT}), "the caller's statement"),
        ]
        return " and ".join(name for is_missing, name in names if is_missing)


def _gather(
    kinds: Sequence[EvidenceKind],
    account_id: str,
    amount: int,
    evidence: Sequence[EvidenceItem],
    police_report_above: int | None = None,
    approval_above: int | None = None,
    statement_about: CallerInfo = CallerInfo.HOW_IT_HAPPENED,
) -> _Needs:
    """Pick what the rule asks for and nothing else: more would only reveal more.

    Limits read "up to and including", so only an amount above them needs the extra paper.
    """
    found: list[str] = []
    ask: list[CallerInfo] = []
    missing = {"trace": False, "account_check": False, "approval": False}
    if EvidenceKind.TRACE in kinds:
        traces = _traces(evidence, account_id)
        found += traces
        missing["trace"] = not traces
    if EvidenceKind.ACCOUNT_CHECK in kinds:
        checked = _account_checks(evidence, account_id)
        found += checked
        missing["account_check"] = not checked
    if EvidenceKind.STATEMENT in kinds:
        said = _best_statement(evidence, statement_about)
        found += said
        if not said:
            ask.append(statement_about)
    always_approval = EvidenceKind.APPROVAL in kinds
    if always_approval or (approval_above is not None and amount > approval_above):
        approvals = _approvals(evidence, account_id, amount)
        found += approvals
        missing["approval"] = not approvals
    always_report = EvidenceKind.FILE in kinds
    if always_report or (police_report_above is not None and amount > police_report_above):
        reports = _police_reports(evidence)
        found += reports
        if not reports:
            ask.append(CallerInfo.POLICE_REPORT)
    return _Needs(tuple(dict.fromkeys(found)), tuple(ask), **missing)


def _traces(evidence: Sequence[EvidenceItem], account_id: str) -> list[str]:
    """Every payment that brought stolen money here; merged money has more than one."""
    return [
        e.evidence_id
        for e in evidence
        if e.kind == EvidenceKind.TRACE and e.account_id in (account_id, None)
    ]


def _account_checks(evidence: Sequence[EvidenceItem], account_id: str) -> list[str]:
    """Our look-up of this very account. The city uses the account id as its evidence id."""
    return [
        e.evidence_id
        for e in evidence
        if e.kind == EvidenceKind.ACCOUNT_CHECK and e.evidence_id == account_id
    ][:1]


def _best_statement(evidence: Sequence[EvidenceItem], about: CallerInfo) -> list[str]:
    """One statement, preferably the one about the matter.

    For a freeze any answer from the caller is a statement, except a one-time code, which is
    a secret. A release needs the words about where the money came from (NB-M03, 2.1).
    """
    said = [e for e in evidence if e.kind == EvidenceKind.STATEMENT]
    fitting = [e for e in said if e.info == about]
    if not fitting and about != CallerInfo.SOURCE_OF_MONEY:
        fitting = [e for e in said if e.info != CallerInfo.ONE_TIME_CODE]
    return [e.evidence_id for e in fitting[-1:]]  # the latest words count


def _approvals(evidence: Sequence[EvidenceItem], account_id: str, amount: int) -> list[str]:
    """An approval counts only for the account and the amount it was given for."""
    return [
        e.evidence_id
        for e in evidence
        if e.kind == EvidenceKind.APPROVAL
        and e.account_id == account_id
        and (e.amount or 0) >= amount
    ][:1]


def _police_reports(evidence: Sequence[EvidenceItem]) -> list[str]:
    """The latest police report (GD copy) from the caller."""
    return [
        e.evidence_id
        for e in evidence
        if e.kind == EvidenceKind.FILE and e.info == CallerInfo.POLICE_REPORT
    ][-1:]


# --- Planning -------------------------------------------------------------------------------


def plan_freeze(
    rulebook: Rulebook,
    account_id: str,
    amount: int,
    at: datetime,
    evidence: Sequence[EvidenceItem],
    requests_already_made: int = 0,
    renewing: bool = False,
) -> FreezePlan:
    """Choose the rule and build requests that meet it. Never splits to dodge a limit."""
    if amount <= 0:
        return FreezePlan(None, blocked="No stolen money is left in this account.")
    permanent, temporary = rulebook.permanent, rulebook.temporary
    if renewing:
        return _plan_renewal(rulebook, account_id, amount, at, evidence)
    if permanent is None and temporary is None:
        return FreezePlan(None, blocked=f"No document in force lets {rulebook.bank} freeze money.")
    if permanent and permanent.one_request_per_account and requests_already_made:
        return FreezePlan(
            permanent,
            blocked=f"{permanent.basis} allows one request per account, and it was already sent.",
        )

    lasting = _needs_to_freeze(permanent, account_id, amount, evidence) if permanent else None
    if permanent and lasting and (lasting.met or not temporary):
        return _as_plan(rulebook, permanent, lasting, amount, at)

    assert temporary is not None  # only a bank with a temporary rule gets this far
    quick = _needs_to_freeze(temporary, account_id, amount, evidence)
    if permanent and lasting and _only_our_homework(lasting):
        return _as_plan(rulebook, permanent, lasting, amount, at)
    later = _needs_to_confirm(temporary, account_id, amount, evidence)
    return _as_plan(rulebook, temporary, quick, amount, at, later)


def _only_our_homework(needs: _Needs) -> bool:
    """An account check takes us a second, so it is no reason to choose a weaker freeze."""
    return needs.account_check and not (needs.ask or needs.approval or needs.trace)


def _plan_renewal(
    rulebook: Rulebook,
    account_id: str,
    amount: int,
    at: datetime,
    evidence: Sequence[EvidenceItem],
) -> FreezePlan:
    """Ask again under the temporary rule, which extends the freeze we already have."""
    rule = rulebook.temporary
    if rule is None or not rule.renewable:
        document = rule.basis if rule else "No document in force"
        reason = "doesn't allow renewing" if rule else "covers temporary freezes here"
        return FreezePlan(rule, blocked=f"{document} {reason}. Confirm the freeze instead.")
    needs = _needs_to_freeze(rule, account_id, amount, evidence)
    later = _needs_to_confirm(rule, account_id, amount, evidence)
    return _as_plan(rulebook, rule, needs, amount, at, later)


def _as_plan(
    rulebook: Rulebook,
    rule: FreezeRule,
    needs: _Needs,
    amount: int,
    at: datetime,
    later: _Needs | None = None,
) -> FreezePlan:
    """`later` is what confirming will need. We ask now, because answers take minutes."""
    ask = tuple(dict.fromkeys((*needs.ask, *(later.ask if later else ()))))
    kind = rule.kind.value.lower()
    requests: tuple[FreezeRequest, ...] = ()
    if needs.met:
        channel = NIGHT if _is_night(rulebook.night_channel, at) else None
        requests = tuple(
            FreezeRequest(part, rule.basis, needs.evidence, channel)
            for part in _parts(rule, amount)
        )
        explanation = f"{rule.basis} allows a {kind} freeze with the evidence we have."
        if len(requests) > 1:
            explanation += f" It takes at most {rule.max_per_request:,} Tk per request."
        elif requests[0].amount < amount:
            explanation += f" It covers at most {rule.max_per_request:,} Tk of the {amount:,} Tk."
        if later and not later.met:
            explanation += f" To keep it, the bank will need {later.missing}."
    else:
        explanation = f"{rule.basis} allows a {kind} freeze, but still needs {needs.missing}."
    return FreezePlan(
        rule=rule,
        requests=requests,
        ask=ask,
        needs_approval=needs.approval or bool(later and later.approval),
        needs_account_check=needs.account_check or bool(later and later.account_check),
        explanation=explanation,
    )


def _parts(rule: FreezeRule, amount: int) -> list[int]:
    """Separate requests only where the bank wants them that way (as DW-C11 does).

    A second temporary request on the same account renews the first instead of adding to
    it, so a temporary freeze is one request, up to its limit.
    """
    largest = rule.max_per_request
    if largest is None or amount <= largest:
        return [amount]
    if rule.kind == FreezeKind.TEMPORARY or rule.one_request_per_account:
        return [largest]
    whole, rest = divmod(amount, largest)
    return [largest] * whole + ([rest] if rest else [])


def _is_night(channel: NightChannel | None, at: datetime) -> bool:
    """From the first minute the main desk is closed until the minute it opens again."""
    if channel is None:
        return False
    now = at.time().replace(second=0, microsecond=0)
    if channel.start <= channel.end:
        return channel.start <= now < channel.end
    return now >= channel.start or now < channel.end  # the night crosses midnight


def _needs_to_freeze(
    rule: FreezeRule, account_id: str, amount: int, evidence: Sequence[EvidenceItem]
) -> _Needs:
    """What the rule wants to see before it freezes anything."""
    return _gather(
        rule.evidence,
        account_id,
        amount,
        evidence,
        police_report_above=rule.police_report_above,
        approval_above=rule.approval_above,
    )


def _needs_to_confirm(
    rule: FreezeRule, account_id: str, amount: int, evidence: Sequence[EvidenceItem]
) -> _Needs:
    """A rule can name special evidence for confirming. Otherwise it wants what a request wants."""
    permanent = rule.kind == FreezeKind.PERMANENT
    report_above = rule.confirm_police_report_above
    if report_above is None and permanent:
        report_above = rule.police_report_above
    return _gather(
        rule.confirm_evidence or rule.evidence,
        account_id,
        amount,
        evidence,
        police_report_above=report_above,
        approval_above=rule.approval_above if permanent else None,
    )


def plan_confirm(
    rulebook: Rulebook,
    account_id: str,
    amount: int,
    evidence: Sequence[EvidenceItem],
    kind: FreezeKind | None = None,
) -> ConfirmPlan:
    """What a temporary freeze, or one under review after a rule change, needs to stay.

    `kind` is the kind of the freeze. Without it the temporary rule is used if the bank has
    one. A permanent freeze needs this too: when a bank withdraws a rule, it reviews the
    freezes made under it and wants them confirmed under the new one (City Notice 1, 6).
    """
    by_kind = {
        FreezeKind.TEMPORARY: rulebook.temporary or rulebook.permanent,
        FreezeKind.PERMANENT: rulebook.permanent or rulebook.temporary,
    }
    rule = by_kind[kind or FreezeKind.TEMPORARY]
    if rule is None:
        return ConfirmPlan(False, None, explanation="No document in force covers this freeze.")
    needs = _needs_to_confirm(rule, account_id, amount, evidence)
    state = "is ready" if needs.met else f"still needs {needs.missing}"
    return ConfirmPlan(
        ready=needs.met,
        basis=rule.basis,
        evidence=needs.evidence,
        ask=needs.ask,
        explanation=f"Confirming under {rule.basis} {state}.",
        needs_approval=needs.approval,
        needs_account_check=needs.account_check,
    )


def plan_release(
    rulebook: Rulebook,
    account_id: str,
    evidence: Sequence[EvidenceItem],
    any_statement: bool = False,
) -> ReleasePlan:
    """What the bank wants to see before it lifts a freeze. Whether to lift it is release.py.

    `any_statement` is for a freeze of our own that was wrong: its owner never wrote to us,
    so the statement we can show is the one of the caller who reported the theft.
    """
    rule = rulebook.release
    if rule is None:
        text = f"No document in force says how {rulebook.bank} releases a freeze."
        return ReleasePlan(False, explanation=text)
    needs = _gather(
        rule.evidence,
        account_id,
        0,
        evidence,
        statement_about=CallerInfo.HOW_IT_HAPPENED if any_statement else CallerInfo.SOURCE_OF_MONEY,
    )
    state = "is ready" if needs.met else f"still needs {needs.missing}"
    return ReleasePlan(
        ready=needs.met,
        evidence=needs.evidence,
        ask=needs.ask,
        needs_account_check=needs.account_check,
        explanation=f"A release under {rule.basis} {state}.",
    )


_NEXT_STEP = {
    RejectionReason.BASIS_INVALID: NextStep.REFRESH_RULES,
    RejectionReason.EVIDENCE_MISSING: NextStep.ASK_FOR_EVIDENCE,
    RejectionReason.POLICE_REPORT_REQUIRED: NextStep.ASK_FOR_POLICE_REPORT,
    RejectionReason.OVER_LIMIT: NextStep.SPLIT_OR_ESCALATE,
    RejectionReason.WRONG_CHANNEL: NextStep.SWITCH_CHANNEL,
    RejectionReason.DUPLICATE_REQUEST: NextStep.CHECK_EXISTING,
    RejectionReason.INSUFFICIENT_BALANCE: NextStep.TRACE_AGAIN,
    RejectionReason.FREEZE_ENDED: NextStep.REQUEST_AGAIN,
}


def after_rejection(reason: RejectionReason) -> NextStep:
    """A refusal tells us what to fix. Sending the same request again never helps."""
    return _NEXT_STEP.get(reason, NextStep.STOP)
