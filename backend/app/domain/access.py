"""Who may be told what about an account (City Notice 2).

Being able to see a record is not permission to talk about it. Customers may ask about
their own accounts. Anybody else needs a full check: the one-time code sent to the
account's phone and a correct description of its recent activity. Marriage or family
makes no difference, and the bank login tells us reliably who is writing.

After a SIM change in the last 72 hours the code goes to whoever holds the new SIM, so it
proves nothing. Then we don't even send one, and only knowledge of the account counts.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.history import MATERIAL_TAKA, about_the_same
from app.domain.models import Account, AccountTransfer, Caller, CallerInfo, Claim

CODE_DISTRUST = timedelta(hours=72)  # CN-02, section 4
RECENT_ACTIVITY = timedelta(days=45)  # one full month of salary, rent and bills
MOST_OF_WHAT_IS_SAID = 2 / 3  # a mistake is human, a list of guesses is not knowledge


@dataclass(frozen=True, slots=True)
class AccessDecision:
    """May this caller hear details, and if not, what would prove that they may."""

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
    if account.account_id in caller.accounts or (
        account.customer_id is not None and account.customer_id == caller.customer_id
    ):
        return AccessDecision(True, "The caller owns the account (City Notice 2, 2.1).")
    if not account.connected:
        return AccessDecision(False, "The account's bank shares nothing that we could pass on.")
    if activity_matches is False:
        return AccessDecision(False, "The caller could not describe the account's activity.")

    if code_is_worthless(account, now):
        if activity_matches:
            return AccessDecision(True, "The SIM is new, but the caller knows the account well.")
        return AccessDecision(
            False,
            "The SIM was changed within 72 hours, so a code proves nothing (City Notice 2, 4).",
            ask=(CallerInfo.RECENT_ACTIVITY,),
        )
    if code_matches is False:
        return AccessDecision(False, "The one-time code was wrong.")
    if code_matches and activity_matches:
        return AccessDecision(True, "The code and the recent activity are correct.")
    checks = (
        (CallerInfo.ONE_TIME_CODE, code_matches),
        (CallerInfo.RECENT_ACTIVITY, activity_matches),
    )
    return AccessDecision(
        False,
        "Somebody else's account: a code and the recent activity are needed (City Notice 2, 3).",
        send_code=code_matches is None,
        ask=tuple(info for info, done in checks if done is None),
    )


def code_is_worthless(account: Account, now: datetime) -> bool:
    """True when the SIM changed so recently that the code may reach a thief."""
    return account.sim_changed is not None and now - account.sim_changed <= CODE_DISTRUST


def activity_matches_records(
    claim: Claim, history: Sequence[AccountTransfer], at_least: int = 1
) -> bool:
    """Does the caller's description of recent activity fit the account's real transfers?

    Somebody who uses the account knows its large movements. Small change proves nothing,
    because a guess of 100 Tk is nearly always right somewhere. Pass only transfers that the
    caller can't know from their own account, and ask for more of them (`at_least`) when a
    one-time code can't support the answer.
    """
    newest = max((t.at for t in history), default=None)
    if newest is None:
        return False
    recent = [t for t in history if t.at >= newest - RECENT_ACTIVITY]
    named = len(set(claim.transfer_refs) & {t.ref for t in recent})
    large = {t.amount for t in recent if t.amount >= MATERIAL_TAKA}
    said = [amount for amount in claim.amounts if amount >= MATERIAL_TAKA]
    right = [amount for amount in said if any(about_the_same(amount, real) for real in large)]
    if named + len(right) < at_least:
        return False
    return bool(named) or len(right) >= MOST_OF_WHAT_IS_SAID * len(claim.amounts)
