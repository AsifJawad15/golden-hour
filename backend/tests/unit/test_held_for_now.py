"""Money that a bank may still let go must never be shown as safe."""

import pytest

from app.api.case_detail import held_for_now
from app.infrastructure.db.tables import Case, CaseAccount, FreezeRecord


def freeze(account: str, amount: int, kind: str, status: str = "ACTIVE") -> FreezeRecord:
    """A freeze of this case."""
    return FreezeRecord(account_id=account, amount=amount, kind=kind, status=status)


SAFE = freeze("A", 8_000, "PERMANENT")


@pytest.mark.parametrize(
    ("still_there", "other", "for_now"),
    [
        (12_000, freeze("B", 12_000, "TEMPORARY"), 12_000),
        (2_000, freeze("B", 12_000, "TEMPORARY"), 2_000),  # the rest left before the freeze
        (12_000, freeze("B", 12_000, "PERMANENT", "UNDER_REVIEW"), 12_000),
        (12_000, freeze("B", 12_000, "PERMANENT"), 0),
        (0, freeze("B", 12_000, "TEMPORARY", "LAPSED"), 0),
    ],
)
def test_each_account_is_counted_on_its_own(
    still_there: int, other: FreezeRecord, for_now: int
) -> None:
    accounts = [
        CaseAccount(account_id="A", stolen_resting=8_000),
        CaseAccount(account_id="B", stolen_resting=still_there),
    ]
    case = Case(frozen_amount=8_000 + still_there)
    assert held_for_now(case, accounts, [SAFE, other]) == for_now
