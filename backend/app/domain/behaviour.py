"""Describe what an account does, in neutral sentences without names or numbers of accounts.

The scorecard knows the patterns we thought of. Thieves invent new ones. In doubtful cases a
language model also reads this description and may notice something the scorecard has no sign
for. Its view stays capped, and these sentences come straight from the bank records.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta

from app.domain.history import before, earlier_months, largest_payment_in, material_floor, party
from app.domain.models import CASH, Account, AccountTransfer, Direction

RECENT = timedelta(days=3)
MOST_LINES = 10  # enough for one busy night, and short enough to stay cheap


def describe_behaviour(
    label: str, account: Account, history: Sequence[AccountTransfer], now: datetime
) -> list[str]:
    """What kind of account it is, what is normal for it, and what happened in these days."""
    lines = [f"{label} is a {account.type.lower()} account, opened in {account.opened:%B %Y}."]
    months = earlier_months(account, now)
    if months:
        low, high = min(m.money_in for m in months), max(m.money_in for m in months)
        count = round(sum(m.count for m in months) / len(months))
        lines.append(
            f"{label} received {low:,} to {high:,} Tk a month in the {len(months)} months before, "
            f"with about {count} transfers a month."
        )
    else:
        lines.append(f"{label} had no activity in the months before.")
    past = before(history, now - RECENT)
    if past:
        largest = largest_payment_in(past)
        lines.append(f"The largest payment {label} received before these days was {largest:,} Tk.")
    if account.sim_changed and now - account.sim_changed <= timedelta(days=14):
        lines.append(f"The SIM of {label} was changed on {account.sim_changed:%d %B at %H:%M}.")
    if not account.connected:
        lines.append(f"The bank of {label} shows only basic facts.")
    known = {party(t) for t in past}
    recent = [t for t in history if t.at >= now - RECENT]
    floor = material_floor(max((t.amount for t in recent), default=0))
    large = sorted((t for t in recent if t.amount >= floor), key=lambda t: t.at)
    lines += [_line(label, t, known) for t in large[-MOST_LINES:]]
    return lines


def _line(label: str, t: AccountTransfer, known: set[str | None]) -> str:
    """One transfer, saying whether the two sides dealt before."""
    came_in = t.direction == Direction.IN
    if party(t) == CASH or t.other_bank == CASH:
        what = "was paid in as cash" if came_in else "was taken out as cash"
        return f"{t.at:%d %b %H:%M}: {t.amount:,} Tk {what} at {label}."
    dealt = t.dealt_before if t.dealt_before is not None else party(t) in known
    other = "somebody it dealt with before" if dealt else "somebody it never dealt with before"
    way = "received" if came_in else "sent"
    memo = f' with the memo "{t.memo[:60]}"' if t.memo else ""
    side = "from" if came_in else "to"
    return f"{t.at:%d %b %H:%M}: {label} {way} {t.amount:,} Tk {side} {other}{memo}."
