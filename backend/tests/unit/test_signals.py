"""Is this account moving stolen money? Each test is a story an officer would recognise."""

from datetime import date, timedelta

import pytest

from app.domain.models import CASH, Band, Bank, MonthTotals, Reason, UsualActivity
from app.domain.signals import (
    CORRECTION_LIMIT,
    HIGH_FROM,
    MIDDLE_FROM,
    POINTS,
    STORY_LIMIT,
    AccountContext,
    PastCorrection,
    assess_account,
    matching_corrections,
)
from tests.unit.builders import (
    account,
    at,
    hop,
    money_in,
    money_out,
    months,
    transfer,
)

NOW = at("22:58")
TRUE_REPORT = (Reason("RECORD_CONFIRMS", 20, "As reported."), Reason("OWNER_REPORTS", 5, "Own."))
GUIDE = (
    UsualActivity("STUDENT", 20_000, 7_500),
    UsualActivity("PERSONAL", 60_000, 45_000),
    UsualActivity("SALARY", 80_000, 45_000),
    UsualActivity("BUSINESS", None, None),
    UsualActivity("AGENT", 65_000, 9_000),
)
# A modest but ordinary account: its own cash, and small noise that means nothing.
QUIET_PAST = [
    money_in("own1", CASH, 6_000, "09:00", days_ago=24),
    money_out("own2", CASH, 5_500, "19:00", days_ago=14),
    money_in("own3", CASH, 6_000, "09:00", days_ago=54),
    money_out("own4", CASH, 5_500, "19:00", days_ago=44),
    money_in("noise1", "cousin", 500, "10:00", days_ago=20, memo="thanks"),
    money_out("noise2", "grocer", 640, "20:00", days_ago=26, memo="bazar"),
]


def arrived(amount=30_000, clock="22:50", source="victim", ref="theft"):
    """The stolen payment into the account under test."""
    return transfer(ref, source, "receiver", amount, clock)


def context(*arrivals, depth=1, **more):
    """What is known around the account: a true report and the bank's guide."""
    more.setdefault("now", NOW)
    more.setdefault("report_reasons", TRUE_REPORT)
    more.setdefault("usual_activity", GUIDE)
    return AccountContext(arrivals=tuple(hop(t, depth=depth) for t in arrivals), **more)


def judge(receiver=None, history=(), ctx=None, amount=30_000):
    """Assess the receiver minutes after the stolen payment arrived."""
    theft = arrived(amount)
    rows = [money_in("theft", "victim", amount, "22:50"), *history]
    return assess_account(receiver or account(), rows, ctx or context(theft))


def codes(result):
    """The names of the reasons, to compare sets."""
    return {r.code for r in result.reasons}


# --- The early minutes, when acting still helps -----------------------------------------


def test_fresh_money_from_a_stranger_in_an_unusual_amount_is_frozen_at_once():
    """Nothing has left yet. Waiting for proof would mean watching the money go."""
    result = judge(history=QUIET_PAST)
    assert result.band != Band.LOW
    assert {"REPORT_CONFIRMED", "FIRST_PAYMENT", "UNUSUAL_FOR_ACCOUNT"} <= codes(result)
    assert any("left the account yet" in text for text in result.unsure)


def test_a_dormant_account_that_wakes_up_for_a_large_payment_is_highly_suspect():
    """A few cash pairs months ago and nothing since: a history made to look used."""
    sleeper = account(type="STUDENT", monthly=months(5_000, 2, ("2026-07", "2026-08")))
    past = [
        money_in("c1", CASH, 5_000, "11:00", days_ago=178),
        money_out("c2", CASH, 4_900, "18:00", days_ago=170),
        money_in("c3", CASH, 5_000, "15:00", days_ago=147),
        money_out("c4", CASH, 4_900, "15:00", days_ago=139),
    ]
    result = judge(sleeper, past, amount=20_000)
    assert result.band == Band.HIGH
    assert "HOLLOW_HISTORY" in codes(result)


def test_an_account_at_a_bank_that_is_not_connected_can_still_be_judged():
    sky = account(
        bank=Bank.SKY,
        type="SALARY",
        connected=False,
        monthly=months(12_500, 2, ("2026-07", "2026-08")),
    )
    rows = [money_in("theft", None, 35_000, "22:54", memo=None, dealt_before=False)]
    result = assess_account(sky, rows, context(arrived(35_000, "22:54")))
    assert result.band != Band.LOW
    assert any("not connected" in text for text in result.unsure)


def test_an_empty_history_is_said_openly_and_does_not_stop_us():
    """Age proves nothing either way (BC-C08), but a true report deserves a light freeze."""
    newcomer = account(monthly=(), opened=date(2026, 12, 20))
    result = judge(newcomer)
    assert result.band == Band.MIDDLE
    assert any("no earlier activity" in text for text in result.unsure)


def test_the_age_of_an_account_never_changes_the_score():
    """BC-C08: a six year old account with a clean past had been sold to a fraudster."""
    old = judge(account(opened=date(2015, 1, 1)), QUIET_PAST)
    new = judge(account(opened=date(2026, 12, 30)), QUIET_PAST)
    assert old.score == new.score


# --- The pattern of a mule --------------------------------------------------------------


def test_an_account_that_did_the_same_to_others_tonight_is_highly_suspect_before_it_moves():
    """Three strangers pay in one evening, and the first two amounts already left as cash."""
    tonight = [
        money_in("v1", "stranger1", 9_500, "21:47"),
        money_out("o1", CASH, 9_000, "22:03"),
        money_in("v2", "stranger2", 7_000, "22:21"),
        money_out("o2", CASH, 6_650, "22:38"),
    ]
    result = judge(history=[*tonight, *QUIET_PAST], amount=12_000)
    assert result.band == Band.HIGH
    assert {"SEVERAL_NEW_PAYERS", "PASSED_ON_FAST", "KEPT_A_CUT"} <= codes(result)


def test_most_of_the_money_leaving_within_the_hour_counts():
    left = [money_out("atm", CASH, 28_200, "23:20")]
    result = judge(history=[*left, *QUIET_PAST], ctx=context(arrived(), now=at("23:25")))
    assert {"PASSED_ON_FAST", "KEPT_A_CUT"} <= codes(result)
    assert result.band == Band.HIGH


def test_a_cut_kept_from_earlier_victims_still_counts_when_this_money_leaves_whole():
    rows = [
        money_in("v1", "stranger1", 9_500, "21:47"),
        money_out("o1", CASH, 9_000, "22:03"),
        money_out("atm", CASH, 30_000, "23:20"),
    ]
    result = judge(history=[*rows, *QUIET_PAST], ctx=context(arrived(), now=at("23:25")))
    assert {"PASSED_ON_FAST", "KEPT_A_CUT"} <= codes(result)


def test_money_that_leaves_much_later_is_not_passed_on_fast():
    left = [money_out("atm", CASH, 28_200, "01:20", days_ago=-1)]
    result = judge(history=[*left, *QUIET_PAST], ctx=context(arrived(), now=at("01:30", -1)))
    assert "PASSED_ON_FAST" not in codes(result)


def test_paying_the_usual_landlord_is_not_passing_on():
    rows = [
        money_out("rent", "landlord", 25_000, "23:00"),
        money_out("rent0", "landlord", 25_000, "10:00", days_ago=30),
    ]
    assert "PASSED_ON_FAST" not in codes(judge(history=[*rows, *QUIET_PAST]))


def test_the_next_account_in_a_chain_is_suspected_through_its_sender():
    second = transfer("onward", "mule", "receiver", 50_000, "23:04")
    rows = [money_in("onward", "mule", 50_000, "23:04"), *QUIET_PAST]
    chain = context(second, depth=2, upstream_is_suspect=True, now=at("23:05"))
    result = assess_account(account(type="SALARY"), rows, chain)
    assert "SENT_BY_SUSPECT" in codes(result)
    assert result.band != Band.LOW


def test_other_independent_victims_raise_the_score():
    alone = judge(history=QUIET_PAST)
    others = judge(history=QUIET_PAST, ctx=context(arrived(), other_reports=1))
    assert others.score > alone.score


def test_a_sold_account_is_caught_through_everything_together():
    """BC-C08: six years of salary, then a new SIM, four strangers, and a shared phone."""
    sold = account(
        type="SALARY",
        opened=date(2020, 5, 1),
        monthly=months(32_000, 9),
        sim_changed=at("18:00", days_ago=3),
        phone_fingerprint="same-phone",
    )
    salary = [
        money_in(f"pay{i}", "employer", 32_000, "09:00", days_ago=30 * i, memo="salary")
        for i in range(1, 6)
    ]
    week = []
    for i in range(3):
        week.append(money_in(f"s{i}", f"stranger{i}", 20_000, "18:00", days_ago=3 - i))
        week.append(money_out(f"x{i}", CASH, 18_800, "18:40", days_ago=3 - i))
    partner = account("partner", phone_fingerprint="same-phone")
    ctx = context(arrived(20_000), next_accounts={"partner": partner})
    result = judge(sold, [*week, *salary], ctx, amount=20_000)
    assert result.band == Band.HIGH
    assert {"RECENT_SIM_CHANGE", "SHARED_PHONE", "SEVERAL_NEW_PAYERS"} <= codes(result)


# --- No single sign is proof (City Notice 3, section 2) ---------------------------------


@pytest.mark.parametrize("code", [c for c, points in POINTS.items() if points > 0])
def test_no_single_sign_reaches_even_the_middle_band(code):
    assert POINTS[code] < MIDDLE_FROM < HIGH_FROM


def test_the_report_and_the_models_opinion_together_cannot_reach_high():
    assert POINTS["REPORT_CONFIRMED"] + STORY_LIMIT < HIGH_FROM


def test_a_sim_change_or_a_shared_phone_alone_says_nothing():
    """City Notice 2, section 4: people lose phones every day."""
    plain = account(sim_changed=at("18:00", days_ago=2), phone_fingerprint="p")
    ctx = context(
        arrived(300), next_accounts={"n": account("n", phone_fingerprint="p")}, report_reasons=()
    )
    result = judge(plain, QUIET_PAST, ctx, amount=300)
    assert not {"RECENT_SIM_CHANGE", "SHARED_PHONE"} & codes(result)


def test_the_models_opinion_is_capped():
    low, high = (
        judge(history=QUIET_PAST, ctx=context(arrived(), story_points=p, story_why="Why."))
        for p in (-500, 500)
    )
    assert high.score - low.score <= 2 * STORY_LIMIT


# --- Honest people who receive stolen money ---------------------------------------------

SHOP = account(type="BUSINESS", monthly=months(48_000, 9))
SHOP_PAST = [
    money_in(f"sales{i}", CASH, 46_000, "16:00", days_ago=30 * i, memo="sales") for i in range(1, 6)
] + [
    money_out(f"stock{i}", "supplier", 41_000, "08:00", days_ago=30 * i - 11, memo="stock")
    for i in range(1, 6)
]


def test_an_honest_shop_is_never_frozen_even_when_the_buyer_paid_with_stolen_money():
    """City Notice 3, section 3."""
    sale = context(arrived(18_500), depth=2, upstream_is_suspect=True, other_reports=2)
    result = judge(SHOP, SHOP_PAST, sale, amount=18_500)
    assert result.band == Band.LOW
    assert "HONEST_TRADE" in codes(result)


def test_an_honest_shop_may_bank_its_cash_and_pay_its_supplier():
    busy = [money_out("stock-now", "supplier", 41_000, "22:55", memo="stock")]
    assert judge(SHOP, [*busy, *SHOP_PAST], amount=18_500).band == Band.LOW
    cash = [money_out("cash-now", CASH, 18_000, "22:55")]
    past = [*SHOP_PAST, money_out("cash-then", CASH, 20_000, "10:00", days_ago=20)]
    assert judge(SHOP, [*cash, *past], amount=18_500).band == Band.LOW


def test_a_young_shop_is_as_honest_as_an_old_one():
    young = account(
        type="BUSINESS",
        opened=date(2026, 11, 1),
        monthly=months(40_000, 30, ("2026-11", "2026-12")),
    )
    assert judge(young, amount=2_600).band == Band.LOW


def test_a_shop_at_a_bank_that_is_not_connected_is_known_by_its_months():
    sky_shop = account(bank=Bank.SKY, type="BUSINESS", connected=False, monthly=months(40_000, 55))
    rows = [money_in("theft", None, 9_000, "22:50", memo=None, dealt_before=False)]
    result = assess_account(sky_shop, rows, context(arrived(9_000)))
    assert result.band == Band.LOW


def test_cash_we_cannot_compare_does_not_count_against_a_shop():
    """Skyline shows only tonight, so we can't know that this shop banks cash every week."""
    sky_shop = account(bank=Bank.SKY, type="BUSINESS", connected=False, monthly=months(40_000, 55))
    rows = [
        money_in("theft", None, 9_000, "22:50", memo=None, dealt_before=False),
        money_out("cash", CASH, 9_000, "22:55", memo=None, dealt_before=False),
    ]
    assert assess_account(sky_shop, rows, context(arrived(9_000))).band == Band.LOW


def test_a_shop_front_that_passes_on_a_huge_payment_is_not_protected():
    """Real-looking trade, but the payment is far out of its scale and leaves at once."""
    onward = [money_out("onward", "stranger", 390_000, "22:55")]
    result = judge(SHOP, [*onward, *SHOP_PAST], amount=400_000)
    assert result.band == Band.HIGH
    assert "HONEST_TRADE" not in codes(result)


def test_a_shop_with_a_payment_out_of_scale_is_held_and_asked_not_condemned():
    result = judge(SHOP, SHOP_PAST, amount=130_000)
    assert result.band == Band.MIDDLE
    assert any("larger than its usual trade" in text for text in result.unsure)


def test_a_shop_that_forwards_everything_to_a_stranger_loses_its_protection():
    onward = [money_out("onward", "stranger", 17_500, "22:55")]
    result = judge(SHOP, [*onward, *SHOP_PAST], amount=18_500)
    assert result.band != Band.LOW


def test_a_genuine_agent_with_two_way_traffic_is_not_a_mule():
    """Doel handbook, section 3: strangers, quick payouts and a commission are its work."""
    agent = account(type="AGENT", bank=Bank.DOEL, monthly=months(62_000, 60))
    tonight = [
        money_in("c1", "customer1", 6_000, "22:20"),
        money_out("c2", CASH, 5_900, "22:25"),
        money_in("c3", "customer2", 7_000, "22:30"),
        money_out("c4", CASH, 6_900, "22:35"),
        money_out("c5", CASH, 7_900, "22:56"),
    ]
    result = judge(agent, tonight, amount=8_000)
    assert result.band == Band.LOW
    assert "GENUINE_AGENT" in codes(result)
    assert not {"SEVERAL_NEW_PAYERS", "KEPT_A_CUT", "PASSED_ON_FAST"} & codes(result)


def test_an_agent_without_earlier_traffic_is_judged_like_anybody():
    so_called = account(type="AGENT", bank=Bank.DOEL, monthly=())
    left = [money_out("atm", CASH, 28_500, "22:56")]
    assert judge(so_called, left).band != Band.LOW


def test_a_payer_with_a_past_here_protects_the_account():
    """The payer came back: an advance first, now the balance."""
    past = [
        money_in("first", "victim", 9_000, "10:00", days_ago=30, memo="advance"),
        money_in("second", "victim", 9_000, "10:00", days_ago=10),
    ]
    result = judge(history=[*past, *QUIET_PAST])
    assert result.band == Band.LOW
    assert "PAID_BEFORE" in codes(result)


def test_one_silent_earlier_payment_weighs_much_but_decides_nothing():
    past = [money_in("first", "victim", 5_000, "10:00", days_ago=6)]
    tonight = [
        money_in("v1", "stranger1", 9_500, "21:47"),
        money_out("o1", CASH, 9_000, "22:03"),
        money_in("v2", "stranger2", 7_000, "22:21"),
        money_out("o2", CASH, 6_650, "22:38"),
    ]
    assert judge(history=[*past, *QUIET_PAST]).band == Band.LOW
    assert judge(history=[*past, *tonight, *QUIET_PAST]).band != Band.LOW


def test_business_between_two_suspects_is_no_protection():
    past = [
        money_in("first", "victim", 30_000, "10:00", days_ago=30),
        money_in("second", "victim", 12_000, "10:00", days_ago=10),
    ]
    ctx = context(arrived(), depth=2, upstream_is_suspect=True)
    assert "PAID_BEFORE" not in codes(judge(history=[*past, *QUIET_PAST], ctx=ctx))


def test_a_monthly_payment_of_the_same_kind_is_never_frozen():
    past = [
        money_in(f"t{i}", "victim", 8_000, "19:00", days_ago=30 * i, memo="tuition")
        for i in range(1, 4)
    ]
    result = judge(history=[*past, *QUIET_PAST], amount=8_000)
    assert result.band == Band.LOW
    assert "RECURRING_PAYMENT" in codes(result)


def test_a_tutor_with_many_payers_receives_an_ordinary_payment():
    past = [
        money_in("p1", "parent1", 8_000, "19:00", days_ago=30, memo="tuition"),
        money_in("p2", "parent2", 6_000, "19:00", days_ago=29, memo="tuition"),
        money_in("p3", "parent3", 5_000, "19:00", days_ago=28, memo="tuition fee"),
    ]
    tutor = account(monthly=months(20_000, 9))
    result = judge(tutor, past, amount=6_000)
    assert result.band == Band.LOW
    assert "ORDINARY_FOR_ACCOUNT" in codes(result)


# --- What officers taught us ------------------------------------------------------------


def correction(verdict, signals=("FIRST_PAYMENT", "UNUSUAL_FOR_ACCOUNT"), ref="lesson"):
    """An officer's correction of a case with the given signs."""
    return PastCorrection(ref, verdict, "An officer explained why.", signals)


def test_a_correction_shifts_a_similar_case_and_is_named():
    plain = judge(history=QUIET_PAST)
    for verdict, sign in (("SHOULD_FREEZE", 1), ("SHOULD_NOT_FREEZE", -1)):
        ctx = context(arrived(), corrections=(correction(verdict),))
        result = judge(history=QUIET_PAST, ctx=ctx)
        assert sign * (result.score - plain.score) > 0
        reason = next(r for r in result.reasons if r.code == "PAST_CORRECTION")
        assert reason.evidence == ("lesson",)


def test_many_corrections_still_shift_only_a_little():
    many = tuple(correction("SHOULD_FREEZE", ref=f"l{i}") for i in range(20))
    plain = judge(history=QUIET_PAST)
    shifted = judge(history=QUIET_PAST, ctx=context(arrived(), corrections=many))
    assert shifted.score - plain.score <= CORRECTION_LIMIT


def test_a_correction_cannot_freeze_an_honest_shop_or_an_old_acquaintance():
    seen = ("HONEST_TRADE", "PAID_BEFORE", "UNUSUAL_FOR_ACCOUNT", "REPORT_CONFIRMED")
    many = tuple(correction("SHOULD_FREEZE", seen, f"l{i}") for i in range(9))
    shop = judge(SHOP, SHOP_PAST, context(arrived(18_500), corrections=many), amount=18_500)
    assert shop.band == Band.LOW


def test_opinions_alone_never_lift_a_freeze_but_facts_do():
    """A lesson from another case and the model's doubt change nothing about this payment."""
    opinions = {"corrections": (correction("SHOULD_NOT_FREEZE"),) * 2, "story_points": -15}
    before = judge(history=QUIET_PAST, ctx=context(arrived(10_000)), amount=10_000)
    shaken = context(arrived(10_000), already_held=True, **opinions)
    held = judge(history=QUIET_PAST, ctx=shaken, amount=10_000)
    assert before.band == held.band == Band.MIDDLE
    assert held.score < before.score
    if held.score < MIDDLE_FROM:
        assert any("have not changed" in doubt for doubt in held.unsure)

    quarrel = (*TRUE_REPORT, Reason("QUARREL_OVER_GOODS", -40, "The caller corrected it."))
    corrected = context(arrived(10_000), already_held=True, report_reasons=quarrel)
    assert judge(history=QUIET_PAST, ctx=corrected, amount=10_000).band == Band.LOW


def test_a_correction_cannot_make_a_freeze_without_other_evidence():
    ctx = context(arrived(300), report_reasons=(), corrections=(correction("SHOULD_FREEZE", ()),))
    result = judge(history=QUIET_PAST, ctx=ctx, amount=300)
    assert "PAST_CORRECTION" not in codes(result)


def test_only_corrections_of_similar_cases_match():
    alike, unlike = (
        correction("SHOULD_FREEZE"),
        correction("SHOULD_FREEZE", ("HOLLOW_HISTORY", "KEPT_A_CUT", "SHARED_PHONE"), "other"),
    )
    found = matching_corrections(["FIRST_PAYMENT", "UNUSUAL_FOR_ACCOUNT"], [alike, unlike])
    assert found == (alike,)


# --- The record an officer reads --------------------------------------------------------


def test_the_reasons_add_up_to_the_score():
    for result in (judge(history=QUIET_PAST), judge(SHOP, SHOP_PAST, amount=18_500)):
        total = sum(r.points for r in result.reasons)
        assert result.score == max(0, min(100, total))


def test_reasons_never_name_an_account():
    """Another bank may read the sentence, so ids stay in `evidence`, which is filtered."""
    tonight = [money_out("x", "secret-account", 29_000, "22:55")]
    result = judge(history=[*tonight, *QUIET_PAST])
    told = " ".join([*(r.text for r in result.reasons), *result.unsure])
    assert not any(name in told for name in ("secret-account", "victim", "receiver"))


def test_every_reason_has_points_in_the_table():
    result = judge(history=QUIET_PAST, ctx=context(arrived(), story_points=7, story_why="Why."))
    assert codes(result) - {"STORY"} <= set(POINTS)


def test_the_bands_follow_the_score():
    for amount in (300, 4_000, 30_000, 300_000):
        result = judge(history=QUIET_PAST, amount=amount)
        expected = (
            Band.HIGH
            if result.score >= HIGH_FROM
            else Band.MIDDLE
            if result.score >= MIDDLE_FROM
            else Band.LOW
        )
        assert result.band == expected


def test_the_current_month_is_not_used_as_its_own_yardstick():
    """Tonight's theft is already in this month's total."""
    with_tonight = (*months(8_000), MonthTotals("2027-01", 30_000, 0, 1))
    assert judge(account(monthly=with_tonight), QUIET_PAST).score == judge(history=QUIET_PAST).score


def test_an_account_reached_by_no_money_is_not_suspected():
    result = assess_account(account(), QUIET_PAST, context())
    assert result.band == Band.LOW


def test_an_ordinary_week_later_the_sim_change_is_old_news():
    old = account(sim_changed=NOW - timedelta(days=8))
    assert "RECENT_SIM_CHANGE" not in codes(judge(old, QUIET_PAST))
