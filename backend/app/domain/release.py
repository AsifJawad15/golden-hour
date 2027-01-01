"""Judge a request to lift a freeze: was it a mistake, or is somebody lying?"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.domain.models import (
    Account,
    AccountTransfer,
    Assessment,
    Claim,
    Freeze,
    Reason,
    Transfer,
)


class ReleaseVerdict(StrEnum):
    RELEASE = "RELEASE"
    REFUSE = "REFUSE"
    ASK_SOURCE = "ASK_SOURCE"  # the caller hasn't said where the money came from


@dataclass(frozen=True, slots=True)
class ReleaseAssessment:
    verdict: ReleaseVerdict
    score: int  # positive speaks for release
    reasons: tuple[Reason, ...]
    frozen_payment: str | None  # the transfer whose money is frozen
    unsure: tuple[str, ...] = ()


def find_frozen_payment(
    freeze: Freeze, history: Sequence[AccountTransfer]
) -> AccountTransfer | None:
    """The incoming payment that the freeze most likely holds."""
    raise NotImplementedError


def assess_release(
    account: Account,
    history: Sequence[AccountTransfer],
    freeze: Freeze,
    frozen_payment: AccountTransfer | None,
    statement: Claim | None,
    theft_assessment: Assessment | None = None,
    victim_reported: Transfer | None = None,
) -> ReleaseAssessment:
    """Owning the account is not a reason to release. The records must support the story."""
    raise NotImplementedError
