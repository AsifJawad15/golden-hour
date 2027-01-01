"""Which payment the caller means, and whether the records support the story."""

import pytest

from app.domain.models import CASH, CallerInfo, Intent, StoryType
from app.domain.report_check import check_report, find_disputed_transfer, find_related_payments
from tests.unit.builders import account, caller, claim, money_in, money_out, transfer

THEFT = transfer("theft", "victim", "stranger", 20_000, "22:51")
QUIET_PAST = [
    money_out("groceries", "grocer", 460, "13:00", days_ago=20, memo="bazar"),
    money_out("cash", CASH, 5_400, "17:00", days_ago=22),
]
HISTORY = [money_out("theft", "stranger", 20_000, "22:51"), *QUIET_PAST]


def codes(result):
    """The names of the reasons, to compare sets."""
    return {r.code for r in result.reasons}


# --- Finding the payment ----------------------------------------------------------------


def test_the_named_payment_is_used_when_it_fits():
    pick = find_disputed_transfer(claim(20_000), "theft", {"victim": HISTORY})
    assert pick.ref == "theft"


def test_a_named_payment_wins_even_when_the_caller_is_a_little_wrong_about_the_amount():
    """NB-M03, 1.4: a customer may be wrong about how much was taken."""
    pick = find_disputed_transfer(claim(25_000), "theft", {"victim": HISTORY})
    assert pick.ref == "theft"


def test_a_named_payment_gives_way_to_the_one_that_was_described():
    """People tap the wrong line in the app: a 120 Tk fare instead of the 20,000 Tk theft."""
    history = [money_out("fare", "ticket", 120, "22:55"), *HISTORY]
    pick = find_disputed_transfer(claim(20_000), "fare", {"victim": history})
    assert pick.ref == "theft"
    assert "fare" in pick.candidates


def test_a_payment_of_somebody_else_may_be_named():
    """City Notice 2, 2.2: anyone may report a theft from someone else's account."""
    pick = find_disputed_transfer(claim(85_000), "mothers", {"son": QUIET_PAST})
    assert pick.ref == "mothers"


def test_a_rounded_amount_finds_the_payment():
    history = [money_out("stock", "new-shop", 34_850, "22:54"), *QUIET_PAST]
    assert find_disputed_transfer(claim(35_000), None, {"victim": history}).ref == "stock"


def test_a_reference_read_from_a_file_finds_the_payment():
    pick = find_disputed_transfer(claim(), None, {"victim": HISTORY}, file_refs=["theft"])
    assert pick.ref == "theft"


def test_an_amount_read_from_a_file_finds_the_payment():
    pick = find_disputed_transfer(claim(), None, {"victim": HISTORY}, file_amounts=[20_000])
    assert pick.ref == "theft"


def test_an_old_payment_of_the_same_amount_is_not_meant():
    history = [*HISTORY, money_out("old", "landlord", 20_000, "10:00", days_ago=30)]
    assert find_disputed_transfer(claim(20_000), None, {"victim": history}).ref == "theft"


def test_two_equal_payments_are_told_apart_by_the_recipient():
    history = [*HISTORY, money_out("twin", "other-stranger", 20_000, "21:10")]
    pick = find_disputed_transfer(claim(20_000), None, {"victim": history})
    assert pick.ref is None
    assert set(pick.candidates) == {"theft", "twin"}
    assert pick.ask == CallerInfo.RECIPIENT


def test_two_equal_payments_are_told_apart_by_the_time():
    history = [*HISTORY, money_out("twin", "other-stranger", 20_000, "18:10")]
    pick = find_disputed_transfer(claim(20_000, claimed_time="10:50 pm"), None, {"v": history})
    assert pick.ref == "theft"


def test_a_total_over_several_payments_finds_the_first_of_them():
    history = [
        money_out("p1", "x", 20_000, "23:03"),
        money_out("p2", "y", 22_000, "23:04"),
        money_out("p3", "z", 18_000, "23:05"),
        *QUIET_PAST,
    ]
    assert find_disputed_transfer(claim(60_000), None, {"victim": history}).ref == "p1"


def test_the_only_large_payment_to_a_stranger_is_found_without_an_amount():
    assert find_disputed_transfer(claim(), None, {"victim": HISTORY}).ref == "theft"


def test_nothing_to_go_on_asks_for_the_amount_and_time():
    pick = find_disputed_transfer(claim(), None, {"victim": QUIET_PAST})
    assert (pick.ref, pick.ask) == (None, CallerInfo.AMOUNT_AND_TIME)


def test_an_amount_that_matches_nothing_asks_for_the_transfer():
    pick = find_disputed_transfer(claim(77_000), None, {"victim": QUIET_PAST})
    assert (pick.ref, pick.ask) == (None, CallerInfo.TRANSACTION_ID)


# --- Other payments of the same theft ---------------------------------------------------

P1 = transfer("p1", "victim", "x", 20_000, "23:03")
SEVERAL = [
    money_out("p1", "x", 20_000, "23:03"),
    money_out("p2", "y", 22_000, "23:04"),
    money_out("p3", "z", 18_000, "23:05"),
    *QUIET_PAST,
]


def test_payments_that_add_up_to_the_stated_total_belong_together():
    assert set(find_related_payments(P1, claim(60_000), SEVERAL)) == {"p2", "p3"}


def test_only_the_payments_that_make_up_the_total_belong():
    """42,000 is the first and the second. The third is somebody's rent."""
    assert find_related_payments(P1, claim(42_000), SEVERAL) == ("p2",)


def test_twice_means_twice():
    history = [
        money_out("p1", "x", 25_000, "23:19"),
        money_out("p2", "y", 25_000, "23:20"),
        *QUIET_PAST,
    ]
    first = transfer("p1", "victim", "x", 25_000, "23:19")
    assert find_related_payments(first, claim(several_payments=True), history) == ("p2",)
    assert find_related_payments(first, claim(25_000, several_payments=True), history) == ("p2",)


def test_timing_alone_is_enough_when_the_caller_gave_no_amount():
    assert set(find_related_payments(P1, claim(), SEVERAL)) == {"p2", "p3"}


def test_timing_alone_is_not_enough_when_the_named_payment_covers_the_claim():
    assert find_related_payments(P1, claim(20_000), SEVERAL) == ()


@pytest.mark.parametrize(
    "ordinary",
    [
        money_out("fare", "ticket", 400, "23:04"),  # small
        money_out("atm", CASH, 20_000, "23:04"),  # the owner's own cash
        money_out("late", "y", 22_000, "23:50"),  # much later
        money_out("bill", "internet", 6_000, "23:04", memo="internet bill"),  # names a purchase
        money_in("gift", "aunt", 22_000, "23:04"),  # came in
    ],
    ids=lambda t: t.ref,
)
def test_ordinary_payments_are_never_swept_in(ordinary):
    history = [SEVERAL[0], ordinary, *QUIET_PAST]
    for story in (claim(), claim(several_payments=True)):
        assert find_related_payments(P1, story, history) == ()


def test_a_bill_to_a_known_payee_is_never_swept_in():
    """Even when it would fill the stated total exactly."""
    history = [
        SEVERAL[0],
        money_out("rent", "landlord", 22_000, "23:04"),
        money_out("rent-before", "landlord", 400, "12:00", days_ago=30),
    ]
    assert find_related_payments(P1, claim(42_000, several_payments=True), history) == ()


# --- Does the record support the story? -------------------------------------------------


def check(story, disputed=THEFT, history=HISTORY, who=None):
    """Check a story against the standard theft, unless told otherwise."""
    return check_report(who or caller("victim"), story, disputed, account("victim"), history)


def test_a_true_report_by_the_owner_is_actionable():
    result = check(claim(20_000))
    assert result.actionable and result.caller_owns_account
    assert sum(r.points for r in result.reasons) == 25


def test_a_relative_may_report_but_it_weighs_less():
    """City Notice 2, 2.2."""
    son = caller("son", customer_id="customer-son")
    result = check(claim(20_000, on_behalf_of_other=True), who=son)
    assert result.actionable
    assert not result.caller_owns_account
    own = sum(r.points for r in check(claim(20_000)).reasons)
    assert sum(r.points for r in result.reasons) < own
    assert result.unsure


def test_a_wrong_amount_is_corrected_by_the_records_not_punished():
    result = check(claim(30_000))
    assert result.actionable
    assert "AMOUNT_DIFFERS" in codes(result)
    assert any("20,000" in r.text for r in result.reasons)


def test_a_total_over_several_payments_agrees_with_the_record():
    result = check(claim(60_000), disputed=P1, history=SEVERAL)
    assert "RECORD_CONFIRMS" in codes(result)


def test_a_claim_that_describes_another_event_is_not_actionable():
    fare = transfer("fare", "victim", "ticket", 120, "22:55")
    result = check(claim(50_000), disputed=fare)
    assert not result.actionable
    assert "DIFFERENT_EVENT" in codes(result)


def test_a_debt_quarrel_is_not_a_theft():
    """The caller paid the same shop an advance. The 'theft' is the balance."""
    balance = transfer("theft", "victim", "shop", 18_500, "21:36", memo="phone baki")
    history = [
        money_out("theft", "shop", 18_500, "21:36", memo="phone baki"),
        money_out("first", "shop", 5_000, "20:14", days_ago=22, memo="phone advance"),
    ]
    result = check(claim(18_500), disputed=balance, history=history)
    assert not result.actionable
    assert "DEALT_BEFORE" in codes(result)


def test_an_unauthorised_payment_to_somebody_paid_before_is_not_actionable():
    history = [*HISTORY, money_out("before", "stranger", 9_000, "10:00", days_ago=40)]
    assert not check(claim(20_000), history=history).actionable


def test_a_long_confidence_trick_is_still_heard():
    """Tricked people sometimes paid the same fraudster once before. We act, but say so."""
    history = [*HISTORY, money_out("before", "stranger", 5_000, "10:00", days_ago=6)]
    result = check(claim(20_000, story=StoryType.DECEIVED), history=history)
    assert result.actionable
    assert result.unsure


def test_small_change_between_neighbours_is_not_a_relationship():
    history = [
        *HISTORY,
        money_out("a", "stranger", 150, "10:00", days_ago=40, memo="dhar ferot"),
        money_in("b", "stranger", 300, "10:00", days_ago=30, memo="thanks"),
    ]
    assert check(claim(20_000), history=history).actionable


def test_two_payments_in_one_evening_are_one_theft_not_a_relationship():
    history = [*HISTORY, money_out("fee", "stranger", 5_000, "20:30")]
    assert check(claim(20_000), history=history).actionable


def test_a_memo_about_goods_does_not_excuse_a_false_supplier():
    """A fraudster who pretends to be the supplier is paid with an honest memo."""
    paid = transfer("theft", "victim", "stranger", 130_000, "22:57", memo="stock payment")
    history = [
        money_out("theft", "stranger", 130_000, "22:57", memo="stock payment"),
        money_out("stock", "real-supplier", 165_000, "20:00", days_ago=18, memo="stock"),
    ]
    result = check(claim(130_000, story=StoryType.DECEIVED), disputed=paid, history=history)
    assert result.actionable


def test_a_goods_memo_weakens_the_claim_that_the_owner_did_not_pay():
    paid = transfer("theft", "victim", "stranger", 20_000, "22:51", memo="sofa order")
    assert "MEMO_NAMES_GOODS" in codes(check(claim(20_000), disputed=paid))


def test_a_clear_quarrel_about_goods_is_not_actionable():
    quarrel = claim(20_000, intent=Intent.COMMERCIAL_DISPUTE, story=StoryType.NOT_THEFT)
    assert not check(quarrel).actionable


def test_an_uncertain_reading_does_not_silence_a_victim():
    """The reader may be wrong, and waiting can lose the money."""
    unclear = claim(20_000, intent=Intent.COMMERCIAL_DISPUTE, confidence=0.4)
    result = check(unclear)
    assert result.actionable
    assert result.unsure


def test_money_the_caller_received_was_not_stolen_from_them():
    result = check(claim(20_000), who=caller("stranger", customer_id="customer-stranger"))
    assert not result.actionable
