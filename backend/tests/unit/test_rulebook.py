"""Which bank document applies, and what a request needs. Modelled on the city's documents."""

from dataclasses import replace
from datetime import date

import pytest

from app.domain.models import (
    Bank,
    CallerInfo,
    EvidenceKind,
    FreezeKind,
    FreezeRule,
    NightChannel,
    Policy,
    RejectionReason,
    ReleaseRule,
    UsualActivity,
)
from app.domain.rulebook import (
    NextStep,
    after_rejection,
    plan_confirm,
    plan_freeze,
    plan_release,
    resolve_rulebook,
)
from tests.unit.builders import (
    account_check,
    approval,
    at,
    police_report,
    statement,
    time,
    trace_evidence,
)

TRACE, CHECK, SAID = EvidenceKind.TRACE, EvidenceKind.ACCOUNT_CHECK, EvidenceKind.STATEMENT
NOW = at("23:00")


def permanent(basis, *evidence, **more):
    """A permanent freeze rule that wants a trace, unless told otherwise."""
    return FreezeRule(basis, FreezeKind.PERMANENT, evidence or (TRACE,), **more)


def temporary(basis, *evidence, **more):
    """A temporary freeze rule that wants a trace, unless told otherwise."""
    return FreezeRule(basis, FreezeKind.TEMPORARY, evidence or (TRACE,), **more)


def policy(document_id, issuer, effective, *rules, circular=False, **more):
    """One bank document after reading."""
    return Policy(
        document_id=document_id,
        issuer=issuer,
        title=document_id,
        issued=more.pop("issued", effective),
        effective=effective,
        is_circular=circular,
        freeze_rules=rules,
        **more,
    )


# The shape of each bank's rules, with invented document names.
OLD_MANUAL = policy("M1", "NEON", date(2024, 7, 1), permanent("M1"))
MANUAL = policy(
    "M2", "NEON", date(2026, 2, 1), permanent("M2", police_report_above=25_000), replaces="M1"
)
TRIAL = policy(
    "C1", "NEON", date(2026, 6, 1), temporary("C1", max_per_request=40_000), circular=True
)
QUICK = policy(
    "C2",
    "NEON",
    date(2026, 12, 1),
    temporary(
        "C2",
        TRACE,
        SAID,
        lasts_minutes=30,
        renewable=True,
        confirm_evidence=(TRACE,),
        confirm_police_report_above=25_000,
    ),
    circular=True,
    replaces="C1",
)
NEON = [OLD_MANUAL, MANUAL, TRIAL, QUICK]
SPLITTING = policy("D1", "DOEL", date(2026, 10, 1), permanent("D1", max_per_request=50_000))
STRICT = policy(
    "B1",
    "BCB",
    date(2026, 3, 1),
    permanent("B1", approval_above=100_000, one_request_per_account=True),
)
NIGHT_DESK = policy(
    "O2",
    "OHB",
    date(2026, 10, 1),
    circular=True,
    night_channel=NightChannel("O2", time("23:30"), time("06:00")),
)
HARBOUR = [policy("O1", "OHB", date(2025, 11, 1), permanent("O1", TRACE, CHECK)), NIGHT_DESK]


def book(bank, *policies, when=NOW):
    """The rules in force at a bank, tonight at 23:00 unless told otherwise."""
    return resolve_rulebook(bank, policies, when)


NEON_BOOK = book(Bank.NEON, *NEON)
DOEL_BOOK = book(Bank.DOEL, SPLITTING)
BCB_BOOK = book(Bank.BCB, STRICT)
OHB_BOOK = book(Bank.OHB, *HARBOUR)


def plan(rulebook, amount, *evidence, when=NOW, **more):
    """Plan a freeze of the account under test."""
    return plan_freeze(rulebook, "receiver", amount, when, evidence, **more)


# --- City Notice 1: which document applies ----------------------------------------------


def test_an_office_that_may_not_issue_rules_has_no_force():
    """Point 1. However urgent it sounds and whatever it claims to override."""
    fake = policy(
        "FAKE",
        "Byte City Fraud Control Council",
        date(2026, 12, 28),
        permanent("FAKE", SAID),
        circular=True,
        replaces="M2",
    )
    rules = book(Bank.NEON, *NEON, fake)
    assert rules.permanent.basis == "M2"
    assert "may not issue" in dict(rules.set_aside)["FAKE"]


def test_a_bank_only_rules_its_own_accounts():
    """Point 2."""
    assert book(Bank.BCB, SPLITTING).permanent is None


def test_a_city_rule_applies_at_every_bank():
    city = policy("CITY-RULE", "CITY", date(2026, 1, 1), permanent("CITY-RULE"))
    assert book(Bank.SKY, city).permanent.basis == "CITY-RULE"


def test_the_later_effective_date_wins():
    """Point 3. The date it takes effect counts, not the date it was written."""
    first = policy("X1", "DOEL", date(2026, 5, 1), permanent("X1"), issued=date(2026, 4, 30))
    later = policy("X2", "DOEL", date(2026, 6, 1), permanent("X2"), issued=date(2026, 1, 1))
    assert book(Bank.DOEL, later, first).permanent.basis == "X2"


def test_a_circular_wins_over_a_manual_even_if_the_manual_is_newer():
    """Point 3."""
    circular = policy("X1", "DOEL", date(2026, 5, 1), permanent("X1"), circular=True)
    manual = policy("X2", "DOEL", date(2026, 6, 1), permanent("X2"))
    rules = book(Bank.DOEL, circular, manual)
    assert rules.permanent.basis == "X1"
    assert "X2" in dict(rules.set_aside)


@pytest.mark.parametrize(("days", "in_force"), [(1, False), (0, True), (-1, True)])
def test_a_document_has_no_force_before_its_effective_date(days, in_force):
    """Point 4, with the day itself included."""
    coming = policy("X", "DOEL", at("00:00", -days).date(), permanent("X"))
    rules = book(Bank.DOEL, coming)
    assert (rules.permanent is not None) == in_force
    assert ("X" in dict(rules.set_aside)) != in_force


def test_a_replaced_document_does_not_apply():
    assert NEON_BOOK.permanent.basis == "M2"
    assert NEON_BOOK.temporary.basis == "C2"
    assert {"M1", "C1"} <= set(dict(NEON_BOOK.set_aside))


def test_a_document_is_replaced_only_once_the_new_one_is_in_force():
    early = book(Bank.NEON, *NEON, when=at("12:00", days_ago=40))
    assert early.temporary.basis == "C1"


def test_another_banks_document_cannot_replace_ours():
    intruder = policy("Z", "SKY", date(2026, 12, 1), permanent("Z"), replaces="M2")
    assert book(Bank.NEON, *NEON, intruder).permanent.basis == "M2"


def test_a_withdrawn_document_stops_applying_at_that_minute():
    """Point 6: banks may withdraw a rule at any time, also in the middle of a night."""
    ends = replace(QUICK, withdrawn_at=at("23:48"))
    before, after = (book(Bank.NEON, MANUAL, ends, when=at(t)) for t in ("23:47", "23:48"))
    assert before.temporary.basis == "C2"
    assert after.temporary is None
    assert "withdrawn" in dict(after.set_aside)["C2"]


def test_a_trial_does_not_come_back_when_its_successor_is_withdrawn():
    ended = replace(QUICK, withdrawn_at=at("22:00"))
    assert book(Bank.NEON, MANUAL, TRIAL, ended).temporary is None


def test_a_circular_replaces_one_section_and_leaves_the_rest():
    handbook = policy(
        "H",
        "DOEL",
        date(2026, 5, 1),
        permanent("H", max_per_request=30_000),
        release_rule=ReleaseRule("H", (CHECK, SAID)),
        usual_activity=(UsualActivity("STUDENT", 15_000, 8_000),),
    )
    circular = policy(
        "D2", "DOEL", date(2026, 10, 1), permanent("D2", max_per_request=50_000), circular=True
    )
    rules = book(Bank.DOEL, handbook, circular)
    assert rules.permanent.max_per_request == 50_000
    assert rules.release.basis == "H"
    assert rules.usual_activity[0].largest_payment == 8_000


def test_reasons_for_setting_documents_aside_can_be_joined_into_a_sentence():
    fake = policy("FAKE", "Some Council", date(2026, 1, 1), permanent("FAKE"))
    coming = policy("SOON", "NEON", date(2027, 2, 1), permanent("SOON"))
    gone = replace(TRIAL, document_id="GONE", withdrawn_at=at("12:00"))
    weaker = policy("OLDER", "NEON", date(2026, 1, 5), permanent("OLDER"))
    reasons = dict(book(Bank.NEON, *NEON, fake, coming, gone, weaker).set_aside)
    assert {"FAKE", "SOON", "GONE", "OLDER", "M1", "C1"} <= set(reasons)
    assert not [why for why in reasons.values() if why.endswith(".")]


def test_a_bank_without_any_rule_gives_an_empty_rulebook():
    nothing = plan(book(Bank.SKY), 5_000, trace_evidence("t"))
    assert nothing.requests == ()
    assert nothing.blocked


# --- Planning a freeze ------------------------------------------------------------------


def test_a_trace_is_enough_up_to_and_including_the_limit():
    at_limit = plan(NEON_BOOK, 25_000, trace_evidence("t"))
    assert at_limit.rule.kind == FreezeKind.PERMANENT
    assert [(r.amount, r.basis, r.evidence) for r in at_limit.requests] == [(25_000, "M2", ("t",))]
    assert at_limit.ask == ()


def test_above_the_limit_a_temporary_freeze_comes_first_and_the_report_is_asked_for():
    """Never wait for a police report while the money can leave."""
    above = plan(NEON_BOOK, 25_001, trace_evidence("t"), statement("s"))
    assert above.rule.kind == FreezeKind.TEMPORARY
    assert above.requests[0].evidence == ("t", "s")
    assert above.ask == (CallerInfo.POLICE_REPORT,)


def test_without_a_statement_both_things_are_asked_for_at_once():
    waiting = plan(NEON_BOOK, 50_000, trace_evidence("t"))
    assert waiting.requests == ()
    assert waiting.ask == (CallerInfo.HOW_IT_HAPPENED, CallerInfo.POLICE_REPORT)


def test_with_the_police_report_the_permanent_rule_is_used():
    full = plan(NEON_BOOK, 50_000, trace_evidence("t"), statement("s"), police_report("f"))
    assert full.rule.kind == FreezeKind.PERMANENT
    assert full.requests[0].evidence == ("t", "f")


def test_only_the_evidence_that_the_rule_asks_for_is_sent():
    everything = (trace_evidence("t"), account_check(), statement("s"), police_report("f"))
    assert plan(NEON_BOOK, 20_000, *everything).requests[0].evidence == ("t",)


def test_a_trace_into_another_account_is_no_evidence():
    missing = plan(DOEL_BOOK, 20_000, trace_evidence("t", "somebody-else"))
    assert missing.requests == ()
    assert "trace" in missing.explanation


def test_every_trace_into_the_account_is_sent():
    merged = plan(DOEL_BOOK, 50_000, trace_evidence("t1"), trace_evidence("t2"))
    assert merged.requests[0].evidence == ("t1", "t2")


def test_a_large_amount_becomes_separate_requests_where_the_bank_wants_that():
    parts = plan(DOEL_BOOK, 120_000, trace_evidence("t")).requests
    assert [r.amount for r in parts] == [50_000, 50_000, 20_000]


@pytest.mark.parametrize(("amount", "parts"), [(50_000, 1), (50_001, 2), (100_000, 2)])
def test_one_request_goes_up_to_and_including_the_maximum(amount, parts):
    requests = plan(DOEL_BOOK, amount, trace_evidence("t")).requests
    assert len(requests) == parts
    assert sum(r.amount for r in requests) == amount


def test_up_to_and_including_the_limit_no_approval_is_needed():
    fine = plan(BCB_BOOK, 100_000, trace_evidence("t"))
    assert [r.amount for r in fine.requests] == [100_000]
    assert not fine.needs_approval


def test_above_the_limit_the_request_waits_for_approval_and_is_never_split():
    waits = plan(BCB_BOOK, 130_000, trace_evidence("t"))
    assert waits.requests == ()
    assert waits.needs_approval
    approved = plan(BCB_BOOK, 130_000, trace_evidence("t"), approval(130_000))
    assert [(r.amount, r.evidence) for r in approved.requests] == [(130_000, ("t", "ok-1"))]


@pytest.mark.parametrize("wrong", [approval(120_000), approval(500_000, "somebody-else")])
def test_an_approval_counts_only_for_its_account_and_amount(wrong):
    waits = plan(BCB_BOOK, 130_000, trace_evidence("t"), wrong)
    assert waits.requests == () and waits.needs_approval


def test_a_second_request_is_not_sent_where_the_bank_refuses_it():
    again = plan(BCB_BOOK, 5_000, trace_evidence("t"), requests_already_made=1)
    assert again.requests == ()
    assert "B1" in again.blocked


def test_an_account_check_is_our_own_homework_not_a_question_to_the_caller():
    first = plan(OHB_BOOK, 9_000, trace_evidence("t"))
    assert first.needs_account_check and first.ask == ()
    ready = plan(OHB_BOOK, 9_000, trace_evidence("t"), account_check())
    assert ready.requests[0].evidence == ("t", "receiver")


@pytest.mark.parametrize(
    ("clock", "channel"),
    [
        ("23:29", None),
        ("23:30", "NIGHT"),
        ("00:00", "NIGHT"),
        ("05:59", "NIGHT"),
        ("06:00", None),
        ("12:00", None),
    ],
)
def test_the_night_desk_takes_over_exactly_when_the_main_desk_closes(clock, channel):
    evidence = (trace_evidence("t"), account_check())
    assert plan(OHB_BOOK, 9_000, *evidence, when=at(clock)).requests[0].channel == channel


def test_a_night_channel_within_one_day_works_too():
    siesta = replace(NIGHT_DESK, night_channel=NightChannel("O2", time("01:00"), time("05:00")))
    rules = book(Bank.OHB, HARBOUR[0], siesta)
    evidence = (trace_evidence("t"), account_check())
    assert plan(rules, 9_000, *evidence, when=at("00:59")).requests[0].channel is None
    assert plan(rules, 9_000, *evidence, when=at("01:00")).requests[0].channel == "NIGHT"


def test_a_temporary_freeze_is_renewed_under_the_same_circular():
    evidence = (trace_evidence("t"), statement("s"))
    renewed = plan(NEON_BOOK, 50_000, *evidence, requests_already_made=1, renewing=True)
    assert renewed.rule.kind == FreezeKind.TEMPORARY
    assert len(renewed.requests) == 1


def test_a_freeze_that_cannot_be_renewed_says_so():
    trial = book(Bank.NEON, TRIAL, when=at("12:00", days_ago=90))
    stuck = plan(trial, 9_000, trace_evidence("t"), requests_already_made=1, renewing=True)
    assert stuck.requests == () and stuck.blocked


def test_a_temporary_freeze_is_never_split_because_a_second_request_only_renews_it():
    trial = book(Bank.NEON, TRIAL, when=at("12:00", days_ago=90))
    requests = plan(trial, 90_000, trace_evidence("t")).requests
    assert [r.amount for r in requests] == [40_000]


def test_a_police_report_threshold_is_never_dodged_by_splitting():
    rule = permanent("X", max_per_request=20_000, police_report_above=25_000)
    rules = book(Bank.DOEL, policy("X", "DOEL", date(2026, 1, 1), rule))
    waits = plan(rules, 60_000, trace_evidence("t"))
    assert waits.requests == ()
    assert waits.ask == (CallerInfo.POLICE_REPORT,)


def test_a_rule_may_want_a_police_report_for_every_amount():
    rule = permanent("X", TRACE, EvidenceKind.FILE)
    rules = book(Bank.DOEL, policy("X", "DOEL", date(2026, 1, 1), rule))
    assert plan(rules, 500, trace_evidence("t")).ask == (CallerInfo.POLICE_REPORT,)
    ready = plan(rules, 500, trace_evidence("t"), police_report("f"))
    assert ready.requests[0].evidence == ("t", "f")


def test_there_is_nothing_to_freeze_once_the_money_is_gone():
    assert plan(NEON_BOOK, 0, trace_evidence("t")).blocked


def test_a_code_is_never_sent_as_a_statement():
    code = statement("s", CallerInfo.ONE_TIME_CODE)
    assert plan(NEON_BOOK, 50_000, trace_evidence("t"), code).requests == ()


def test_the_explanation_names_the_document():
    assert "M2" in plan(NEON_BOOK, 20_000, trace_evidence("t")).explanation
    assert "C2" in plan(NEON_BOOK, 50_000, trace_evidence("t"), statement()).explanation


# --- Keeping a freeze -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "files", "ready"),
    [(25_000, (), True), (25_001, (), False), (25_001, (police_report("f"),), True)],
)
def test_confirming_needs_the_police_report_only_above_the_limit(amount, files, ready):
    confirm = plan_confirm(NEON_BOOK, "receiver", amount, (trace_evidence("t"), *files))
    assert confirm.ready == ready
    assert confirm.basis == "C2"
    assert confirm.ask == (() if ready else (CallerInfo.POLICE_REPORT,))


def test_a_permanent_freeze_under_review_is_confirmed_with_the_new_rules_evidence():
    """A circular arrives at night and now wants the caller's statement as well."""
    new_rule = permanent("D2", TRACE, SAID, max_per_request=50_000)
    rules = book(Bank.DOEL, policy("D2", "DOEL", date(2027, 1, 1), new_rule, circular=True))
    waits = plan_confirm(rules, "receiver", 30_000, (trace_evidence("t"),))
    assert not waits.ready
    assert waits.ask == (CallerInfo.HOW_IT_HAPPENED,)
    ready = plan_confirm(rules, "receiver", 30_000, (trace_evidence("t"), statement("s")))
    assert (ready.ready, ready.basis, ready.evidence) == (True, "D2", ("t", "s"))


def test_the_kind_of_freeze_chooses_the_rule_to_confirm_under():
    evidence = (trace_evidence("t"),)
    assert plan_confirm(NEON_BOOK, "receiver", 9_000, evidence).basis == "C2"
    chosen = plan_confirm(NEON_BOOK, "receiver", 9_000, evidence, kind=FreezeKind.PERMANENT)
    assert chosen.basis == "M2"


def test_confirming_a_large_freeze_may_need_an_approval():
    waits = plan_confirm(BCB_BOOK, "receiver", 130_000, (trace_evidence("t"),))
    assert not waits.ready and waits.needs_approval


# --- Lifting a freeze -------------------------------------------------------------------


def release_book(*evidence):
    """A bank that wants the given evidence for a release."""
    rule = ReleaseRule("R1", evidence)
    return book(Bank.DOEL, policy("R1", "DOEL", date(2026, 1, 1), release_rule=rule))


def test_a_release_needs_the_account_check_and_where_the_money_came_from():
    rules = release_book(CHECK, SAID)
    asks = plan_release(rules, "receiver", ())
    assert not asks.ready and asks.needs_account_check
    assert asks.ask == (CallerInfo.SOURCE_OF_MONEY,)
    said = statement("s", CallerInfo.SOURCE_OF_MONEY)
    ready = plan_release(rules, "receiver", (account_check(), said))
    assert ready.ready and ready.evidence == ("receiver", "s")


def test_how_a_theft_happened_does_not_say_where_money_came_from():
    told = (account_check(), statement("s", CallerInfo.HOW_IT_HAPPENED))
    assert not plan_release(release_book(CHECK, SAID), "receiver", told).ready


def test_some_banks_want_the_trace_of_the_frozen_payment():
    evidence = (account_check(), trace_evidence("t"))
    ready = plan_release(release_book(CHECK, TRACE), "receiver", evidence)
    assert ready.ready and set(ready.evidence) == {"receiver", "t"}


def test_without_a_release_rule_nothing_is_released():
    assert not plan_release(NEON_BOOK, "receiver", (account_check(),)).ready


# --- When a bank says no ----------------------------------------------------------------


def test_every_rejection_has_a_next_step():
    steps = {reason: after_rejection(reason) for reason in RejectionReason}
    assert steps[RejectionReason.INSUFFICIENT_BALANCE] == NextStep.TRACE_AGAIN
    assert steps[RejectionReason.BASIS_INVALID] == NextStep.REFRESH_RULES
    assert steps[RejectionReason.WRONG_CHANNEL] == NextStep.SWITCH_CHANNEL
    assert steps[RejectionReason.DUPLICATE_REQUEST] == NextStep.CHECK_EXISTING
    assert steps[RejectionReason.FREEZE_ENDED] == NextStep.REQUEST_AGAIN
