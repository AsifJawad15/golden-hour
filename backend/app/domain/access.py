"""Who may be told what about an account (City Notice 2)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app.domain.models import Account, AccountTransfer, Caller, CallerInfo, Claim


@dataclass(frozen=True, slots=True)
class AccessDecision:
    allowed: bool
    why: str
    send_code: bool = False  # send a one-time code to the account's phone first
    ask: tuple[CallerInfo, ...] = ()


def may_discuss(
    caller: Caller,
    account: Account,
    now: datetime,
    code_matches: bool | None = None,
    activity_matches: bool | None = None,
) -> AccessDecision:
    """None means not checked yet. A recent SIM change makes a correct code worthless."""
    raise NotImplementedError


def activity_matches_records(claim: Claim, history: Sequence[AccountTransfer]) -> bool:
    """Does the caller's description of recent activity fit the account's real transfers?"""
    raise NotImplementedError
