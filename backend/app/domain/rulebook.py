"""Decide which bank document applies, and what a freeze request must contain."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.models import (
    Bank,
    CallerInfo,
    EvidenceItem,
    FreezeRule,
    Policy,
    RejectionReason,
    Rulebook,
)


@dataclass(frozen=True, slots=True)
class FreezeRequest:
    amount: int
    basis: str
    evidence: tuple[str, ...]
    channel: str | None  # "NIGHT" or None


@dataclass(frozen=True, slots=True)
class FreezePlan:
    """What can be sent now, and what is still missing."""

    rule: FreezeRule | None
    requests: tuple[FreezeRequest, ...] = ()  # ready to send
    ask: tuple[CallerInfo, ...] = ()  # ask the caller for these first
    needs_approval: bool = False  # ESCALATE first
    needs_account_check: bool = False
    explanation: str = ""  # one sentence for the record, naming the document
    blocked: str | None = None  # why nothing can be sent, when that is final


@dataclass(frozen=True, slots=True)
class ConfirmPlan:
    ready: bool
    basis: str | None
    evidence: tuple[str, ...] = ()
    ask: tuple[CallerInfo, ...] = ()
    explanation: str = ""


@dataclass(frozen=True, slots=True)
class ReleasePlan:
    ready: bool
    evidence: tuple[str, ...] = ()
    ask: tuple[CallerInfo, ...] = ()
    needs_account_check: bool = False
    explanation: str = ""


class NextStep(StrEnum):
    ASK_FOR_EVIDENCE = "ASK_FOR_EVIDENCE"
    ASK_FOR_POLICE_REPORT = "ASK_FOR_POLICE_REPORT"
    REFRESH_RULES = "REFRESH_RULES"  # read the documents again, then plan again
    SWITCH_CHANNEL = "SWITCH_CHANNEL"
    SPLIT_OR_ESCALATE = "SPLIT_OR_ESCALATE"
    TRACE_AGAIN = "TRACE_AGAIN"  # the money moved: follow it and lower the amount
    CHECK_EXISTING = "CHECK_EXISTING"  # look at the requests the bank already has
    REQUEST_AGAIN = "REQUEST_AGAIN"
    STOP = "STOP"


def resolve_rulebook(bank: Bank, policies: Sequence[Policy], at: datetime) -> Rulebook:
    """Apply City Notice 1 to find the rules in force at `bank` at the moment `at`."""
    raise NotImplementedError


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
    raise NotImplementedError


def plan_confirm(
    rulebook: Rulebook, account_id: str, amount: int, evidence: Sequence[EvidenceItem]
) -> ConfirmPlan:
    """What a temporary freeze, or one under review after a rule change, needs to stay."""
    raise NotImplementedError


def plan_release(
    rulebook: Rulebook, account_id: str, evidence: Sequence[EvidenceItem]
) -> ReleasePlan:
    raise NotImplementedError


def after_rejection(reason: RejectionReason) -> NextStep:
    raise NotImplementedError
