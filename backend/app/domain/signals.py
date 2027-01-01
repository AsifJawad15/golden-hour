"""Score how likely it is that an account is used to move stolen money."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from app.domain.models import (
    Account,
    AccountTransfer,
    Assessment,
    Hop,
    Reason,
    UsualActivity,
)


@dataclass(frozen=True, slots=True)
class PastCorrection:
    """An officer said an earlier decision was wrong. Shifts similar decisions a little."""

    correction_id: str
    verdict: str  # SHOULD_FREEZE | SHOULD_NOT_FREEZE
    reason: str
    signals: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AccountContext:
    """Everything known around one account that received traced money."""

    now: datetime
    arrivals: tuple[Hop, ...]  # the hops that brought stolen money here
    report_reasons: tuple[Reason, ...] = ()  # from report_check
    story_points: int = 0  # the language model's opinion, -15..15
    story_why: str = ""
    upstream_is_suspect: bool = False  # the account that sent it was scored HIGH
    other_reports: int = 0  # independent victims who reported this account
    usual_activity: tuple[UsualActivity, ...] = ()  # the bank's guide, by account type
    next_accounts: Mapping[str, Account] = field(default_factory=dict)  # where money went on to
    corrections: tuple[PastCorrection, ...] = ()


def assess_account(
    account: Account, history: Sequence[AccountTransfer], context: AccountContext
) -> Assessment:
    """Weigh the evidence for and against, and say what could not be established."""
    raise NotImplementedError


def matching_corrections(
    signals: Sequence[str], corrections: Sequence[PastCorrection]
) -> tuple[PastCorrection, ...]:
    """Corrections of decisions that rested on similar signals."""
    raise NotImplementedError
