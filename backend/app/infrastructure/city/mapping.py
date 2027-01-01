"""City JSON to domain facts.

The only place that knows the city's field names. A phone number stops here: it leaves
as a one-way fingerprint, so accounts can be compared for a shared phone while the
number itself never reaches our memory, database or logs.
"""

import hashlib
import hmac
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.domain.models import (
    Account,
    AccountTransfer,
    Bank,
    Direction,
    Freeze,
    FreezeKind,
    FreezeStatus,
    MonthTotals,
    Transfer,
)

CITY_TIMEZONE = timezone(timedelta(hours=6))


def to_time(value: str) -> datetime:
    """A city time. A bare date, or a time without an offset, is local to the city."""
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=CITY_TIMEZONE)


def phone_fingerprint(phone: str, salt: str) -> str:
    """The same phone always gives the same value, and the value never gives the phone.

    The salt matters: without it, all possible numbers could simply be tried.
    """
    characters = "".join(c for c in phone.upper() if c.isdigit() or c == "X")
    local = characters.removeprefix("88")  # +88 01... and 01... are the same phone
    return hmac.new(salt.encode(), local.encode(), hashlib.sha256).hexdigest()[:24]


def to_transfer(data: dict[str, Any]) -> Transfer:
    """A transfer seen from outside, with both of its sides."""
    return Transfer(
        ref=data["ref"],
        at=to_time(data["at"]),
        amount=int(data["amount"]),
        memo=data.get("memo") or "",
        from_account=data["from_account"],
        from_bank=data["from_bank"],
        to_account=data["to_account"],
        to_bank=data["to_bank"],
    )


def to_account_transfer(data: dict[str, Any]) -> AccountTransfer:
    """A line of an account's history. Banks that have not joined leave `other` and `memo` out."""
    return AccountTransfer(
        ref=data["ref"],
        at=to_time(data["at"]),
        direction=Direction(data["dir"]),
        amount=int(data["amount"]),
        other_bank=data["other_bank"],
        other=data.get("other"),
        memo=data.get("memo"),
        dealt_before=data.get("dealt_before"),
    )


def to_freeze(data: dict[str, Any]) -> Freeze:
    """A freeze as the bank shows it now."""
    return Freeze(
        freeze_id=data["freeze_id"],
        account_id=data["account_id"],
        amount=int(data["amount"]),
        kind=FreezeKind(data["kind"]),
        status=FreezeStatus(data["status"]),
        basis=data.get("basis"),
    )


def to_account(data: dict[str, Any], salt: str) -> Account:
    """Works for both views. A LIMITED one has no owner, phone or balance, and only our freezes."""
    connected = data["view"] == "FULL"
    phone = data.get("phone")
    sim_changed = data.get("sim_changed")
    return Account(
        account_id=data["account_id"],
        bank=Bank(data["bank"]),
        connected=connected,
        type=data["type"],
        opened=date.fromisoformat(data["opened"]),
        monthly=tuple(
            MonthTotals(m["month"], money_in=m["in"], money_out=m["out"], count=m["count"])
            for m in data["monthly"]
        ),
        freezes=tuple(to_freeze(f) for f in data["freezes" if connected else "own_freezes"]),
        customer_id=data.get("customer_id"),
        owner=data.get("owner"),
        phone_fingerprint=phone_fingerprint(phone, salt) if phone else None,
        sim_changed=to_time(sim_changed) if sim_changed else None,
        balance=data.get("balance"),
    )
