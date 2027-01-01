"""Compare what a caller reports with what the bank records say."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.domain.models import (
    Account,
    AccountTransfer,
    Caller,
    CallerInfo,
    Claim,
    Reason,
    Transfer,
)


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


def find_disputed_transfer(
    claim: Claim,
    named_ref: str | None,
    caller_histories: Mapping[str, Sequence[AccountTransfer]],
    file_refs: Sequence[str] = (),
    file_amounts: Sequence[int] = (),
) -> DisputedPick:
    """Use the named transfer, else the one recent payment that fits the claim and files."""
    raise NotImplementedError


def check_report(
    caller: Caller,
    claim: Claim,
    disputed: Transfer,
    payer_account: Account | None,
    payer_history: Sequence[AccountTransfer],
) -> ReportCheck:
    """Does the record support the story? City Notice 2 lets anyone report a theft."""
    raise NotImplementedError
