"""Was the freeze a mistake, or is somebody lying? The records must support the story."""

import pytest

from app.domain.models import (
    CASH,
    Assessment,
    Band,
    Freeze,
    FreezeKind,
    FreezeStatus,
    Intent,
    StoryType,
)
from app.domain.release import ReleaseVerdict, assess_release, find_frozen_payment
from tests.unit.builders import account, claim, money_in, money_out, months, transfer

TUITION = [
    money_in(f"t{i}", "parent", 8_000, "19:00", days_ago=30 * i + 1, memo="tuition")
    for i in range(1, 4)
]


def freeze(amount):
    """An active freeze on the account under test."""
    return Freeze("freeze-1", "receiver", amount, FreezeKind.PERMANENT, FreezeStatus.ACTIVE, "M2")


def said(source, *amounts, summary="The caller asks for the money back."):
    """The owner's words about the frozen money."""
    return claim(
        *amounts,
        intent=Intent.RELEASE_REQUEST,
        story=StoryType.UNKNOWN,
        money_source=source,
        summary=summary,
    )


def codes(result):
    """The names of the reasons, to compare sets."""
    return {r.code for r in result.reasons}


def judge(amount, statement, history, receiver=None, **more):
    """Find the frozen payment and judge the request, as the workflow does."""
    frozen = find_frozen_payment(freeze(amount), history)
    return assess_release(receiver or account(), history, freeze(amount), frozen, statement, **more)


def paid(source, amount, memo="", clock="19:20", days_ago=1):
    """The payment that was frozen last night."""
    return money_in("frozen", source, amount, clock, memo=memo, days_ago=days_ago)


# --- Which payment is held -------------------------------------------------------------------


def test_the_frozen_payment_is_the_latest_one_of_that_amount():
    history = [*TUITION, paid("parent", 8_000, "tuition"), money_in("later", "x", 9_000, "20:00")]
    assert find_frozen_payment(freeze(8_000), history).ref == "frozen"


def test_part_of_a_payment_can_be_frozen():
    history = [money_in("big", "stranger", 50_000, "19:00"), money_in("tea", "x", 90, "20:00")]
    assert find_frozen_payment(freeze(47_000), history).ref == "big"


def test_no_payment_large_enough_means_unknown():
    assert find_frozen_payment(freeze(8_000), [money_out("o", "x", 8_000)]) is None


# --- Releasing -------------------------------------------------------------------------------


def test_a_monthly_tuition_payment_is_released():
    result = judge(8_000, said("OTHER", 8_000), [paid("parent", 8_000, "tuition"), *TUITION])
    assert result.verdict == ReleaseVerdict.RELEASE
    assert result.frozen_payment == "frozen"
    assert "REGULAR_PAYER" in codes(result)


def test_a_salary_from_the_usual_employer_is_released():
    pay = [
        money_in(f"s{i}", "employer", 32_000, "09:00", days_ago=30 * i, memo="salary")
        for i in range(1, 5)
    ]
    history = [paid("employer", 32_000, "salary"), *pay]
    assert judge(32_000, said("SALARY"), history).verdict == ReleaseVerdict.RELEASE


def test_an_honest_shop_gets_its_money_back_though_the_buyer_was_a_thief():
    """City Notice 3, section 3. A victim's report is about the buyer, not about the shop."""
    shop = account(type="BUSINESS", monthly=months(48_000, 9))
    history = [
        paid("buyer", 18_500, "phone order"),
        *(money_in(f"b{i}", CASH, 46_000, "16:00", days_ago=30 * i) for i in range(1, 4)),
    ]
    stolen = transfer("frozen", "buyer", "receiver", 18_500)
    result = judge(18_500, said("SALE"), history, shop, victim_reported=stolen)
    assert result.verdict == ReleaseVerdict.RELEASE


def test_cash_sent_home_every_month_is_recognised_by_its_memo():
    history = [
        money_in("frozen", CASH, 26_000, "11:00", memo="remittance", days_ago=1),
        money_in("r1", CASH, 26_000, "11:00", memo="remittance", days_ago=31),
        money_in("r2", CASH, 25_000, "11:00", memo="remittance", days_ago=61),
    ]
    assert judge(26_000, said("FAMILY"), history).verdict == ReleaseVerdict.RELEASE


# --- Refusing --------------------------------------------------------------------------------


def test_owning_the_account_is_not_a_reason():
    """BC-M04, 2.2."""
    result = judge(28_000, said("OTHER", 28_000), [paid("stranger", 28_000)])
    assert result.verdict == ReleaseVerdict.REFUSE
    assert result.unsure


def test_a_salary_from_somebody_who_never_paid_before_is_refused():
    """NB-M03, 2.2. The real salary always came from another account."""
    history = [
        paid("stranger", 28_000),
        *(
            money_in(f"s{i}", "employer", 16_000, "09:00", days_ago=30 * i, memo="salary")
            for i in range(3, 6)
        ),
    ]
    result = judge(28_000, said("SALARY", 28_000), history)
    assert result.verdict == ReleaseVerdict.REFUSE
    assert {"NEVER_PAID_BEFORE", "EMPLOYER_IS_ANOTHER"} <= codes(result)


def test_words_and_memo_that_disagree_keep_the_freeze():
    """NB-M03, 2.3."""
    result = judge(20_000, said("SALARY"), [paid("stranger", 20_000, "scholarship fee loan")])
    assert result.verdict == ReleaseVerdict.REFUSE
    assert "MEMO_DISAGREES" in codes(result)


@pytest.mark.parametrize("read_as", ["SALARY", "SALE", "RENT", "LOAN", "FAMILY", "OTHER"])
@pytest.mark.parametrize("own_words", ["Ami chatro porai, eta tuition er beton", "ছাত্র পড়াই"])
def test_a_regular_payer_counts_more_than_the_models_label(read_as, own_words):
    """Seen live: a tutor was read as SALARY in one night and as FAMILY in the next."""
    history = [paid("parent", 8_000, "tuition"), *TUITION]
    result = judge(8_000, said(read_as, 8_000), history, own_words=own_words)
    assert result.verdict == ReleaseVerdict.RELEASE


def test_repeating_the_memo_does_not_help_a_stranger():
    """A thief can read the memo too. Only earlier payments make the words count."""
    history = [paid("stranger", 28_000, "salary")]
    result = judge(28_000, said("FAMILY"), history, own_words="eta amar salary")
    assert result.verdict == ReleaseVerdict.REFUSE
    assert "WORDS_MATCH_MEMO" not in codes(result)


def test_strong_theft_signs_outweigh_a_known_payer():
    theft = Assessment(90, Band.HIGH, ())
    history = [paid("parent", 8_000), money_in("once", "parent", 8_000, "10:00", days_ago=30)]
    result = judge(8_000, said("FAMILY"), history, theft_assessment=theft)
    assert result.verdict == ReleaseVerdict.REFUSE


def test_a_sale_by_a_private_person_cannot_be_proven_by_the_records():
    """Perhaps true. We say so instead of pretending to know."""
    result = judge(20_000, said("SALE"), [paid("buyer", 20_000, "sofa sale")])
    assert result.verdict == ReleaseVerdict.REFUSE
    assert result.unsure


def test_an_unknown_payment_is_never_released():
    result = judge(8_000, said("SALARY"), [])
    assert result.verdict == ReleaseVerdict.REFUSE
    assert result.frozen_payment is None and result.unsure


# --- Asking ----------------------------------------------------------------------------------


def test_nothing_said_about_the_money_means_asking():
    history = [paid("parent", 8_000, "tuition"), *TUITION]
    for silent in (None, said(None, 8_000, summary="The caller wants the account opened again.")):
        assert judge(8_000, silent, history).verdict == ReleaseVerdict.ASK_SOURCE


def test_a_source_named_in_the_callers_own_words_is_heard():
    told = said(None, 8_000, summary="The caller teaches students and says this is tuition pay.")
    history = [paid("parent", 8_000, "tuition"), *TUITION]
    assert judge(8_000, told, history).verdict == ReleaseVerdict.RELEASE


def test_the_reasons_add_up_to_the_score():
    result = judge(8_000, said("OTHER"), [paid("parent", 8_000, "tuition"), *TUITION])
    assert result.score == sum(r.points for r in result.reasons)
