"""Who may hear what about an account (City Notice 2)."""

from datetime import timedelta

import pytest

from app.domain.access import activity_matches_records, may_discuss
from app.domain.models import Bank, CallerInfo
from tests.unit.builders import account, at, caller, claim, money_in, money_out

NOW = at("23:00")
HERS = account("hers", customer_id="wife")
HUSBAND = caller("his", customer_id="husband")


def test_customers_may_ask_about_their_own_accounts():
    """2.1. The bank login proves who is writing."""
    assert may_discuss(caller("mine"), account("mine"), NOW).allowed


def test_an_own_account_at_another_bank_counts_too():
    other_bank = account("elsewhere", bank=Bank.DOEL, customer_id="wife")
    assert may_discuss(caller("hers", customer_id="wife"), other_bank, NOW).allowed


def test_being_married_is_not_permission():
    """2.3: whatever the relationship."""
    answer = may_discuss(HUSBAND, HERS, NOW)
    assert not answer.allowed
    assert answer.send_code
    assert set(answer.ask) == {CallerInfo.ONE_TIME_CODE, CallerInfo.RECENT_ACTIVITY}


@pytest.mark.parametrize(
    ("code", "activity", "allowed"),
    [
        (True, True, True),
        (True, None, False),
        (None, True, False),
        (True, False, False),
        (False, True, False),
    ],
)
def test_a_full_check_needs_the_code_and_the_recent_activity(code, activity, allowed):
    answer = may_discuss(HUSBAND, HERS, NOW, code_matches=code, activity_matches=activity)
    assert answer.allowed == allowed


def test_only_what_is_still_missing_is_asked_for():
    answer = may_discuss(HUSBAND, HERS, NOW, code_matches=True)
    assert answer.ask == (CallerInfo.RECENT_ACTIVITY,) and not answer.send_code


def test_a_failed_check_is_not_repeated_until_it_works():
    assert may_discuss(HUSBAND, HERS, NOW, code_matches=False).ask == ()
    assert may_discuss(HUSBAND, HERS, NOW, activity_matches=False).ask == ()


def swapped(hours: float):
    """Her account with a SIM that was changed some hours ago."""
    return account("hers", customer_id="wife", sim_changed=NOW - timedelta(hours=hours))


def test_after_a_recent_sim_change_a_code_proves_nothing():
    """Section 4. Whoever holds the new SIM receives the code."""
    answer = may_discuss(HUSBAND, swapped(20), NOW, code_matches=True)
    assert not answer.allowed
    assert not answer.send_code
    assert answer.ask == (CallerInfo.RECENT_ACTIVITY,)


def test_after_a_recent_sim_change_knowledge_of_the_account_counts():
    assert may_discuss(HUSBAND, swapped(20), NOW, activity_matches=True).allowed


@pytest.mark.parametrize(("hours", "code_is_enough_with_activity"), [(72, False), (72.1, True)])
def test_the_sim_rule_covers_the_last_72_hours(hours, code_is_enough_with_activity):
    answer = may_discuss(HUSBAND, swapped(hours), NOW)
    assert answer.send_code == code_is_enough_with_activity


def test_the_owner_is_not_locked_out_by_a_new_sim():
    """Section 4: people lose phones every day."""
    assert may_discuss(caller("hers", customer_id="wife"), swapped(2), NOW).allowed


def test_a_bank_that_is_not_connected_shares_nothing_to_pass_on():
    limited = account("far", bank=Bank.SKY, connected=False)
    answer = may_discuss(HUSBAND, limited, NOW)
    assert not answer.allowed and answer.ask == () and not answer.send_code


# --- Does the caller know the account? ---------------------------------------------------------

LIFE = [
    money_out("cash", "CASH", 36_000, "13:00", days_ago=24),
    money_in("pay", "employer", 42_000, "08:00", days_ago=29, memo="salary"),
    money_out("tea", "stall", 80, "08:00", days_ago=19),
    money_in("old", "employer", 41_000, "08:00", days_ago=150, memo="salary"),
]


@pytest.mark.parametrize("told", [(42_000,), (42_000, 36_000), (41_900,)])
def test_somebody_who_knows_the_large_movements_knows_the_account(told):
    assert activity_matches_records(claim(*told), LIFE)


@pytest.mark.parametrize(
    "told",
    [(), (80,), (55_000,), (42_000, 1_000, 5_000, 9_000), (41_000 * 2,)],
    ids=["nothing", "small change", "wrong", "a list of guesses", "twice"],
)
def test_guessing_is_not_knowing(told):
    assert not activity_matches_records(claim(*told), LIFE)


def test_naming_a_real_transfer_shows_knowledge():
    assert activity_matches_records(claim(transfer_refs=("pay",)), LIFE)


def test_activity_from_long_ago_is_not_recent():
    only_old = [LIFE[0], money_in("old", "employer", 20_000, "08:00", days_ago=150)]
    assert not activity_matches_records(claim(20_000), only_old)


def test_an_empty_account_can_confirm_nothing():
    assert not activity_matches_records(claim(5_000), [])
