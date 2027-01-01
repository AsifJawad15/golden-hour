"""The case workflow, told as short stories.

The workflow and the database are real. The test moves the clock and plays the banks, so
every story takes a fraction of a second and always ends the same way.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import replace
from datetime import date, timedelta

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.application.ports import FileFacts, StoryOpinion
from app.domain.models import (
    Freeze,
    FreezeKind,
    FreezeStatus,
    Intent,
    MonthTotals,
    StoryType,
)
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import (
    BankTenant,
    Base,
    Case,
    CaseAccount,
    CaseLink,
    Correction,
    Evidence,
    FreezeRecord,
    Message,
    OutboxAction,
    User,
)
from tests.recovery.harness import SERVER
from tests.support.night import END, Night

pytestmark = pytest.mark.asyncio(loop_scope="module")  # one loop, one set of connections

ACCEPTED = {"status": "ACCEPTED", "kind": "PERMANENT", "freeze_id": "freeze-1"}
VICTIM, THIEF, SHOP = "BC-VICTIM", "BC-THIEF", "BC-SHOP"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def database() -> AsyncIterator[Database]:
    """Fresh tables in a database of this file's own."""
    server = await asyncpg.connect(f"postgresql://{SERVER}/postgres")
    with suppress(asyncpg.DuplicateDatabaseError):
        await server.execute("CREATE DATABASE golden_workflow_test")
    await server.close()
    db = Database(f"postgresql+asyncpg://{SERVER}/golden_workflow_test")
    async with db.engine.begin() as setup:
        await setup.run_sync(Base.metadata.drop_all)
        await setup.run_sync(Base.metadata.create_all)
    yield db
    await db.close()


@pytest_asyncio.fixture(loop_scope="module")
async def night(database: Database) -> Night:
    """A night on which somebody was robbed of 20,000 Tk five minutes ago.

    Officers' corrections count for all later nights, so those of earlier tests must go.
    """
    async with database.transaction() as session:
        await session.execute(delete(Correction))
        await session.execute(delete(User))
        await session.execute(delete(BankTenant))
    night = Night(database)
    await night.begin()
    night.opens(VICTIM, balance=50_000)
    night.opens(THIEF)
    night.understands("my money is gone", Intent.THEFT_REPORT, amounts=(20_000,))
    night.understands("he had my code", Intent.THEFT_REPORT)
    return night


async def rob(night: Night, thief: str = THIEF, amount: int = 20_000) -> str:
    """The victim's money goes to the thief, and the victim writes."""
    ref = night.pays(VICTIM, thief, amount, minutes_ago=5)
    await night.writes("m1", "my money is gone", VICTIM, ref)
    return ref


async def test_a_reported_theft_is_frozen_and_closed_as_recovered(night: Night):
    await rob(night)
    request = (await night.asked("REQUEST_FREEZE"))[0].params
    assert (request["account_id"], request["amount"]) == (THIEF, 20_000)
    assert request["basis"] == "RULE-BCB"

    await night.answers("REQUEST_FREEZE", ACCEPTED)
    assert "20,000 Tk" in night.replies["m1"], "the victim hears at once that the money is safe"
    await night.minutes_pass(30)
    assert not night.closed, "the case stays open, because the bank can still change its rule"
    while not night.closed:
        await night.minutes_pass(4)
    assert night.closed["case-1"]["outcome"] == "RECOVERED"
    assert "20,000 Tk" in night.closed["case-1"]["message"]


async def test_a_rule_change_late_in_the_night_does_not_cost_the_freeze(night: Night):
    """Seen live: the case had closed nine minutes before the bank changed its rule."""
    await rob(night)
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    await night.says("HOW_IT_HAPPENED", "he had my code", "ST-1")
    await night.minutes_pass(40)
    await night.event(
        "RULE_CHANGE", bank="BCB", withdrawn="RULE-BCB", freezes_under_review=["freeze-1"],
        document={"id": "RULE-BCB-NEW", "title": "New rule", "body": "text", "attachment": None},
    )  # fmt: skip
    request = (await night.asked("CONFIRM_FREEZE"))[0].params
    assert (request["freeze_id"], request["basis"]) == ("freeze-1", "RULE-BCB-NEW")
    assert "ST-1" in request["evidence"]


async def test_handling_the_same_message_twice_changes_nothing(night: Night):
    ref = await rob(night)
    await night.writes("m1", "my money is gone", VICTIM, ref)
    assert len(await night.asked("REQUEST_FREEZE")) == 1


async def test_an_honest_shop_is_never_frozen(night: Night):
    night.opens(SHOP, "BUSINESS", balance=300_000)
    busy = tuple(MonthTotals(f"2026-{m:02}", 400_000, 380_000, 90) for m in range(7, 13))
    shop = replace(night.accounts[SHOP], monthly=busy, opened=date(2018, 1, 1))
    night.accounts[SHOP] = shop
    for days in range(5, 150, 3):
        for n in range(3):
            night.pays(f"BC-CUSTOMER{days}{n}", SHOP, 15_000 + 700 * n, 1440 * days + n)
        night.pays(SHOP, "BC-SUPPLIER", 30_000, 1440 * days - 90, "stock")
    await rob(night, SHOP)
    assert not await night.asked("REQUEST_FREEZE")
    assert night.closed["case-1"]["outcome"] == "REJECTED"


async def test_somebody_paid_before_is_not_treated_as_a_thief(night: Night):
    night.pays(VICTIM, THIEF, 5_000, minutes_ago=1440 * 20, memo="phone advance")
    night.pays(VICTIM, THIEF, 6_000, minutes_ago=1440 * 50, memo="phone")
    await rob(night)
    assert not await night.asked("REQUEST_FREEZE")
    assert night.closed["case-1"]["outcome"] == "REJECTED"


async def test_an_answer_that_sounds_like_a_quarrel_does_not_end_the_case(night: Night):
    """Seen live: 'the supplier's number told me to pay' was taken for a quarrel over goods."""
    await rob(night)
    night.understands("so the goods come", Intent.COMMERCIAL_DISPUTE, story=StoryType.NOT_THEFT)
    await night.says("HOW_IT_HAPPENED", "I was told to pay so the goods come", "ST-1")
    assert not night.closed
    assert await night.asked("REQUEST_FREEZE")


async def test_our_own_wrong_freeze_is_lifted_when_the_story_falls_apart(night: Night):
    await rob(night)
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    night.understands(
        "he sold me a bad phone", Intent.COMMERCIAL_DISPUTE, story=StoryType.NOT_THEFT
    )
    night.opinion = StoryOpinion(StoryType.NOT_THEFT, -15, "It is a quarrel over a phone.")
    await night.says("HOW_IT_HAPPENED", "he sold me a bad phone", "ST-1")
    lifted = await night.asked("RELEASE_FREEZE")
    assert [a.params["freeze_id"] for a in lifted] == ["freeze-1"]


async def test_a_relative_joins_the_victims_case_and_hears_no_details(night: Night):
    await rob(night)
    night.opens("DW-SON")
    night.understands(
        "my mother was robbed",
        Intent.THEFT_REPORT,
        amounts=(20_000,),
        people=(f"Owner {VICTIM}",),
        on_behalf_of_other=True,
    )
    await night.writes("m2", "my mother was robbed", "DW-SON")
    assert (await night.case()).city_case_id == "case-1"
    assert "20,000" not in night.replies["m2"]


# --- When we were wrong: nobody honest may stay frozen ---------------------------------------


async def it_was_a_quarrel(night: Night) -> None:
    """The caller's answer shows that no theft happened."""
    quarrel = Intent.COMMERCIAL_DISPUTE
    night.understands("he sold me a bad phone", quarrel, story=StoryType.NOT_THEFT)
    night.opinion = StoryOpinion(StoryType.NOT_THEFT, -15, "It is a quarrel over a phone.")
    await night.says("HOW_IT_HAPPENED", "he sold me a bad phone", "ST-1")


async def test_a_case_is_not_closed_while_our_freeze_is_on_its_way(night: Night):
    """The answer takes five minutes and the freeze six, so this order is the normal one."""
    await rob(night)
    await it_was_a_quarrel(night)
    assert not night.closed
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    assert len(await night.asked("RELEASE_FREEZE")) == 1


async def test_lifting_our_freeze_brings_the_proof_that_the_bank_wants(night: Night):
    night.opens("NB-HONEST")
    await rob(night, "NB-HONEST")
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    await it_was_a_quarrel(night)
    evidence = (await night.asked("RELEASE_FREEZE"))[0].params["evidence"]
    assert set(evidence) == {"NB-HONEST", "ST-1"}


async def test_a_freeze_the_bank_will_not_lift_is_reported_openly(night: Night):
    await rob(night)
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    await it_was_a_quarrel(night)
    for _ in range(3):
        refused = {"status": "REJECTED", "reason": "EVIDENCE_MISSING"}
        await night.answers("RELEASE_FREEZE", refused)
    ending = night.closed["case-1"]
    assert ending["outcome"] == "REJECTED"
    assert "No money was frozen" not in ending["report"]
    assert any("An officer must lift the freeze" in text for text in (await night.case()).unsure)


async def test_an_account_that_drops_out_of_the_trail_is_released(night: Night):
    """The first account turns out honest, so the trail no longer reaches the second one."""
    night.opens("BC-SECOND")
    ref = night.pays(VICTIM, THIEF, 20_000, minutes_ago=5)
    night.pays(THIEF, "BC-SECOND", 19_000, minutes_ago=3)
    await night.writes("m1", "my money is gone", VICTIM, ref)
    await night.answers("REQUEST_FREEZE", ACCEPTED, account_id="BC-SECOND")
    await it_was_a_quarrel(night)
    for waiting in await night.asked("REQUEST_FREEZE"):
        refused = {"status": "REJECTED", "reason": "INSUFFICIENT_BALANCE"}
        await night.answers("REQUEST_FREEZE", refused, account_id=waiting.params["account_id"])
    lifted = await night.asked("RELEASE_FREEZE")
    assert [a.params["freeze_id"] for a in lifted] == ["freeze-1"]


async def test_money_that_was_given_back_is_not_frozen_again(night: Night):
    await rob(night)
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    async with night.db.transaction() as session:
        freeze = await session.get_one(FreezeRecord, (night.run.id, "freeze-1"))
        freeze.status = "RELEASED"
    await night.minutes_pass(5)
    assert not await night.asked("REQUEST_FREEZE")


async def test_money_that_left_before_the_freeze_is_not_called_recovered(night: Night):
    await rob(night)
    night.now = night.now.replace(minute=night.now.minute + 4)
    night.pays(THIEF, "CASH", 12_000, minutes_ago=1)
    night.now = night.now.replace(minute=night.now.minute + 2)
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    while not night.closed:
        await night.minutes_pass(4)
    assert night.closed["case-1"]["outcome"] == "PARTIAL"
    assert "8,000 Tk of your 20,000 Tk" in night.closed["case-1"]["message"]
    assert any("more than the stolen money" in text for text in (await night.case()).unsure)


async def test_two_cases_never_freeze_the_same_payment(night: Night):
    """A relative names nothing at first, so they get a case of their own, and then the payment."""
    ref = await rob(night)
    night.opens("DW-SON")
    night.understands("please help my mother", Intent.THEFT_REPORT, on_behalf_of_other=True)
    await night.writes("m2", "please help my mother", "DW-SON")
    await night.says("TRANSACTION_ID", ref, "ST-5")
    assert night.closed["case-2"]["outcome"] == "DUPLICATE"
    assert len(await night.asked("REQUEST_FREEZE")) == 1


async def test_an_officers_correction_is_used_and_shown_in_a_later_similar_case(night: Night):
    await rob(night)
    async with night.db.transaction() as session:
        first = (await session.scalars(select(Case).where(Case.run_id == night.run.id))).one()
        judged = await session.get_one(CaseAccount, (first.id, THIEF))
        session.add(BankTenant(bank="BCB", name="Byte City Bank"))
        officer = User(email="o@x", name="O", password_hash="-", role="OFFICER", bank="BCB")
        session.add(officer)
        await session.flush()
        correction = Correction(
            case_id=first.id, bank="BCB", created_by=officer.id, account_id=THIEF,
            verdict="SHOULD_NOT_FREEZE", reason="He is a tutor.",
            signals=[r["code"] for r in judged.reasons],
        )  # fmt: skip
        session.add(correction)
    later = Night(night.db)
    await later.begin()
    later.opens(VICTIM, balance=50_000)
    later.opens(THIEF)
    later.claims = night.claims
    await rob(later)
    used = (await later.case()).state["corrections_used"]
    assert [(c["reason"], c["from_case"]) for c in used] == [("He is a tutor.", str(first.id))]


@pytest.mark.parametrize("points", [-10, -15])
async def test_an_old_correction_and_an_opinion_do_not_lift_a_freeze(night: Night, points: int):
    """Seen in a review: together they pushed the score below the line, with no new fact."""
    await test_an_officers_correction_is_used_and_shown_in_a_later_similar_case(night)
    async with night.db.transaction() as session:
        correction = (await session.scalars(select(Correction))).one()
    later = Night(night.db)
    await later.begin()
    later.opens(VICTIM, balance=50_000)
    later.opens(THIEF)
    later.claims = night.claims
    await rob(later)
    await later.answers("REQUEST_FREEZE", ACCEPTED)
    later.opinion = StoryOpinion(StoryType.NOT_THEFT, points, "It may be a private matter.")
    await later.says("HOW_IT_HAPPENED", "he had my code", "ST-1")
    case = await later.case()
    assert case.state["corrections_used"][0]["from_case"] == str(correction.case_id)
    assert case.score < 35 and case.band == "MIDDLE"
    assert not await later.asked("RELEASE_FREEZE")


async def test_a_freeze_answered_after_closing_is_still_recorded(night: Night):
    """The bank's answer comes in the last minute, so we wait for it as long as we can."""
    night.now = END - timedelta(minutes=8)
    await rob(night)
    await night.minutes_pass(5.5)
    assert not night.closed, "an answer is on its way, so the case waits until the last minute"
    await night.minutes_pass(1.8)
    assert night.closed["case-1"]["outcome"] == "LOST"
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    case = await night.case()
    assert case.frozen_amount == 20_000
    assert any("after the case was closed" in text for text in case.unsure)


async def test_a_freeze_that_cannot_finish_tonight_is_not_asked_for(night: Night):
    night.now = END - timedelta(minutes=5)
    await rob(night)
    assert not await night.asked("REQUEST_FREEZE")


async def test_victims_are_linked_when_their_money_meets_further_on(night: Night):
    """Two thieves, one account behind them both."""
    for name in ("BC-VICTIM2", "BC-THIEF2", "BC-BOSS"):
        night.opens(name, balance=50_000)
    first = night.pays(VICTIM, THIEF, 20_000, minutes_ago=9)
    night.pays(THIEF, "BC-BOSS", 19_000, minutes_ago=7)
    second = night.pays("BC-VICTIM2", "BC-THIEF2", 30_000, minutes_ago=8)
    night.pays("BC-THIEF2", "BC-BOSS", 29_000, minutes_ago=6)
    await night.writes("m1", "my money is gone", VICTIM, first)
    night.understands("they robbed me too", Intent.THEFT_REPORT, amounts=(30_000,))
    await night.writes("m2", "they robbed me too", "BC-VICTIM2", second)
    async with night.db.transaction() as session:
        links = list(await session.scalars(select(CaseLink).join(Case, Case.id == CaseLink.case_id)
            .where(Case.run_id == night.run.id)))  # fmt: skip
    assert {link.account_id for link in links} == {"BC-BOSS"}
    assert len(links) == 2, "each case shows the other one"


async def test_two_reports_of_one_payment_at_the_same_moment_freeze_it_once(night: Night):
    ref = night.pays(VICTIM, THIEF, 20_000, minutes_ago=5)
    night.opens("DW-SON")
    night.understands("please help my mother", Intent.THEFT_REPORT, on_behalf_of_other=True)
    await asyncio.gather(
        night.writes("m1", "my money is gone", VICTIM, ref),
        night.writes("m2", "please help my mother", "DW-SON", ref),
    )
    assert len(await night.asked("REQUEST_FREEZE")) == 1


# --- When a message is hard to read, or a bank wants more than its paper says -----------------


async def test_a_message_that_may_be_a_quarrel_is_cleared_up_before_any_freeze(night: Night):
    await parcel_is_late(night)
    assert not await night.asked("REQUEST_FREEZE")
    await night.says("HOW_IT_HAPPENED", "he had my code", "ST-1")
    assert await night.asked("REQUEST_FREEZE"), "the answer shows that it was a theft"


async def test_a_slight_doubt_of_the_model_does_not_undo_a_freeze(night: Night):
    await rob(night)
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    night.opinion = StoryOpinion(StoryType.NOT_THEFT, -1, "A slight doubt.")
    await night.says("HOW_IT_HAPPENED", "he had my code", "ST-1")
    assert not await night.asked("RELEASE_FREEZE")


@pytest.mark.parametrize("points", [-9, -10, -15])
async def test_the_models_opinion_alone_never_turns_a_theft_into_a_quarrel(
    night: Night, points: int
):
    """The caller keeps saying it was a theft. Then a strict opinion costs its points, no more."""
    await rob(night)
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    before = (await night.case()).score
    night.opinion = StoryOpinion(StoryType.NOT_THEFT, points, "It may be a private matter.")
    await night.says("HOW_IT_HAPPENED", "he had my code", "ST-1")
    assert (await night.case()).score == before + points
    assert not await night.asked("RELEASE_FREEZE")


async def parcel_is_late(night: Night) -> None:
    """Without a model, a late parcel is read by key words only, with little certainty."""
    late = Intent.COMMERCIAL_DISPUTE
    night.understands("my parcel is late", late, story=StoryType.NOT_THEFT)
    night.claims["my parcel is late"] = replace(night.claims["my parcel is late"], confidence=0.35)
    ref = night.pays(VICTIM, THIEF, 20_000, minutes_ago=5)
    await night.writes("m1", "my parcel is late", VICTIM, ref)


async def test_a_late_parcel_is_never_counted_as_stolen_money(night: Night):
    """The caller promises an answer that never comes. That is no proof of a theft."""
    await parcel_is_late(night)
    await night.answers("ASK_CALLER", {"status": "LATER"}, info="HOW_IT_HAPPENED")
    assert night.closed == {}, "the answer may still come"
    while not night.closed:
        await night.minutes_pass(4)
    assert night.closed["case-1"]["outcome"] == "REJECTED"
    assert "sounds like a quarrel over goods" in night.closed["case-1"]["report"]
    assert not await night.asked("REQUEST_FREEZE")


async def test_a_late_parcel_is_settled_at_once_when_no_answer_can_come(night: Night):
    await parcel_is_late(night)
    await night.answers("ASK_CALLER", {"status": "NONE"}, info="HOW_IT_HAPPENED")
    assert night.closed["case-1"]["outcome"] == "REJECTED"


async def test_we_believe_a_bank_that_wants_more_than_its_paper_says(night: Night):
    await rob(night)
    wants_report = {"status": "REJECTED", "reason": "POLICE_REPORT_REQUIRED"}
    await night.answers("REQUEST_FREEZE", wants_report)
    assert not await night.asked("REQUEST_FREEZE"), "the same request would be refused again"
    assert await night.asked("ASK_CALLER", info="POLICE_REPORT")
    await police_report_arrives(night, amount=20_000)
    request = (await night.asked("REQUEST_FREEZE"))[0].params
    assert "F-1" in request["evidence"]


async def test_a_release_request_is_answered_even_when_the_proof_never_comes(night: Night):
    held = Freeze("held", THIEF, 5_000, FreezeKind.PERMANENT, FreezeStatus.ACTIVE)
    night.accounts[THIEF] = replace(night.accounts[THIEF], freezes=(held,))
    night.understands("please unblock", Intent.RELEASE_REQUEST, amounts=(5_000,))
    await night.writes("m1", "please unblock", THIEF)
    await night.answers("ASK_CALLER", {"status": "LATER"}, info="SOURCE_OF_MONEY")
    await night.minutes_pass((END - night.now).total_seconds() / 60 - 2)
    assert night.closed["case-1"]["outcome"] == "RELEASE_REFUSED"
    assert (await night.case()).frozen_amount == 5_000, "the record shows what stays frozen"


# --- Cases nobody planned for: the model understands, the records decide -----------------------


async def test_a_son_who_writes_the_name_in_another_script_joins_his_mothers_case(night: Night):
    await rob(night)
    night.opens("DW-SON")
    night.understands("amma", Intent.THEFT_REPORT, amounts=(20_000,), on_behalf_of_other=True)
    night.matches = 0
    await night.writes("m2", "amma", "DW-SON")
    assert "20,000 Tk" in night.compared[0], "the model sees what is known about the theft"
    assert (await night.case()).city_case_id == "case-1"


async def test_a_clear_theft_is_frozen_before_any_model_reads_it_again(night: Night):
    """Every model was busy. The money is moving, so the second reading comes later."""
    night.understands("my money is gone", Intent.THEFT_REPORT, read_by="rules")
    await rob(night)
    assert await night.asked("REQUEST_FREEZE")
    assert (await night.case()).state["read_again"] == 0
    await night.minutes_pass(3)
    assert (await night.case()).state["read_again"] == 1


async def test_an_unclear_answer_about_one_account_does_not_hold_up_another(night: Night):
    """The outbox asks a bank for its list. The next account in the trail can't wait for it."""
    night.opens("BC-NEXT")
    await rob(night)
    case = await night.case()
    async with night.db.transaction() as session:
        session.add(
            OutboxAction(
                run_id=night.run.id, case_id=case.id, type="LIST_REQUESTS",
                params={"type": "LIST_REQUESTS"}, idempotency_key=f"recheck:{uuid.uuid4()}:1:1",
                status="STARTED",
            )
        )  # fmt: skip
    night.pays(THIEF, "BC-NEXT", 15_000, minutes_ago=1)
    await night.minutes_pass(3)
    assert await night.asked("REQUEST_FREEZE", account_id="BC-NEXT")


async def scatter(night: Night, pieces: int, each: int, kind: str = "PERSONAL") -> list[str]:
    """Within minutes the thief sends the money on to many accounts."""
    accounts = [f"BC-PIECE{n:02}" for n in range(pieces)]
    ref = night.pays(VICTIM, THIEF, pieces * each, minutes_ago=9)
    for n, account in enumerate(accounts):
        night.opens(account, kind)
        night.pays(THIEF, account, each, minutes_ago=8 - n % 6)
    await night.writes("m1", "my money is gone", VICTIM, ref)
    return accounts


@pytest.mark.parametrize(("pieces", "each"), [(5, 9_000), (20, 2_250), (45, 1_000)])
async def test_money_scattered_over_many_accounts_is_frozen_in_each(
    night: Night, pieces: int, each: int
):
    """However small the pieces are. Together they show what the thief is doing."""
    await scatter(night, pieces, each)
    frozen = {
        a.params["account_id"]: a.params["amount"] for a in await night.asked("REQUEST_FREEZE")
    }
    stolen = pieces * each
    assert sum(frozen.values()) >= 0.9 * stolen
    assert sum(frozen.values()) <= stolen, "never more than was stolen"
    assert all(amount <= each for account, amount in frozen.items() if account != THIEF)


async def test_money_scattered_from_an_account_with_savings_is_frozen_as_well(night: Night):
    """The thief uses a bought account with a salary in it. The pieces are still stolen."""
    night.pays("BC-BOSS", THIEF, 45_000, minutes_ago=20 * 24 * 60)
    await scatter(night, 20, 2_000)
    asked = [a.params for a in await night.asked("REQUEST_FREEZE")]
    pieces = sum(a["amount"] for a in asked if a["account_id"] != THIEF)
    assert pieces >= 36_000 and sum(a["amount"] for a in asked) <= 40_000


async def test_an_honest_receiver_with_a_few_small_payments_is_not_scattering(night: Night):
    """He was paid, then bought three small things from new people. That is ordinary life."""
    for n in range(3):
        night.opens(f"BC-SELLER{n}")
    ref = night.pays(VICTIM, THIEF, 20_000, minutes_ago=30)
    for n in range(3):
        night.pays(THIEF, f"BC-SELLER{n}", 900, minutes_ago=20 - n)
    await night.writes("m1", "my money is gone", VICTIM, ref)
    async with night.db.transaction() as session:
        account = (
            await session.scalars(
                select(CaseAccount).where(
                    CaseAccount.run_id == night.run.id, CaseAccount.account_id == THIEF
                )
            )
        ).one()
    assert "PASSED_ON_FAST" not in {reason["code"] for reason in account.reasons}


async def test_money_given_back_stays_free_but_other_stolen_money_does_not(night: Night):
    """An officer released 12,000 Tk. The other 8,000 Tk in the account are still stolen."""
    await rob(night)
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    async with night.db.transaction() as session:
        freeze = (
            await session.scalars(select(FreezeRecord).where(FreezeRecord.run_id == night.run.id))
        ).one()
        freeze.status, freeze.amount = "RELEASED", 12_000
    await night.minutes_pass(3)
    assert [a.params["amount"] for a in await night.asked("REQUEST_FREEZE")] == [8_000]


@pytest.mark.parametrize(("borrowed", "counts"), [(0, True), (18, False)])
async def test_two_weak_cases_do_not_make_each_other_strong(
    night: Night, borrowed: int, counts: bool
):
    """A case that suspects the account only because of other victims is no second proof."""
    await rob(night)
    async with night.db.transaction() as session:
        first = (
            await session.scalars(
                select(CaseAccount).where(
                    CaseAccount.run_id == night.run.id, CaseAccount.account_id == THIEF
                )
            )
        ).one()
        first.score = 50
        first.reasons = [{"code": "OTHER_REPORT", "points": borrowed, "text": "", "evidence": []}]
    night.opens("BC-SECOND", balance=40_000)
    ref = night.pays("BC-SECOND", THIEF, 30_000, minutes_ago=2)
    await night.writes("m2", "my money is gone", "BC-SECOND", ref)
    async with night.db.transaction() as session:
        judged = await session.scalars(
            select(CaseAccount)
            .join(Case, Case.id == CaseAccount.case_id)
            .where(
                Case.run_id == night.run.id,
                Case.victim_account == "BC-SECOND",
                CaseAccount.account_id == THIEF,
            )
        )
        codes = {reason["code"] for reason in judged.one().reasons}
    assert ("OTHER_REPORT" in codes) == counts


async def test_the_answer_to_a_one_time_code_is_compared_and_kept_as_yes_or_no(night: Night):
    """The result is stored with the answer. The code itself is a secret and is not."""
    night.opens("DW-WIFE")
    night.understands("my wife's account", Intent.ACCOUNT_INFO_REQUEST, account_ids=("DW-WIFE",))
    await night.writes("m1", "my wife's account", VICTIM)
    await night.answers("SEND_CODE", {"code": "481-205"})
    await night.says("ONE_TIME_CODE", "the code is 481205", "ST-1")
    async with night.db.transaction() as session:
        answer = (
            await session.scalars(
                select(Evidence).where(
                    Evidence.run_id == night.run.id, Evidence.evidence_id == "ST-1"
                )
            )
        ).one()
    assert answer.facts["code_matches"] is True
    assert answer.text == ""


async def test_the_memory_of_a_finished_night_is_freed(night: Night):
    await rob(night)
    assert night.desk._case_locks[night.run.id]
    night.desk.forget(night.run)
    assert night.run.id not in night.desk._case_locks


async def test_a_slow_model_does_not_hold_up_an_urgent_theft(night: Night):
    """While the model compares two reports, a third caller's money is frozen all the same."""
    await rob(night)
    night.opens("DW-SON")
    night.opens("BC-THIRD", balance=40_000)
    night.understands("amma", Intent.THEFT_REPORT, amounts=(20_000,), on_behalf_of_other=True)
    night.matches, night.model_is_free = 0, asyncio.Event()
    slow = asyncio.create_task(night.writes("m2", "amma", "DW-SON"))
    await asyncio.wait_for(night.model_was_asked.wait(), 5)

    ref = night.pays("BC-THIRD", THIEF, 30_000, minutes_ago=2)
    await asyncio.wait_for(night.writes("m3", "my money is gone", "BC-THIRD", ref), 5)
    assert 30_000 in [a.params["amount"] for a in await night.asked("REQUEST_FREEZE")]
    night.model_is_free.set()
    await slow
    async with night.db.transaction() as session:
        written = select(Message.city_message_id, Message.case_id)
        cases = dict((await session.execute(written.where(Message.run_id == night.run.id))).all())
    assert cases["m2"] == cases["m1"] != cases["m3"], "and the son still joins his mother's case"


async def test_reports_about_different_amounts_are_never_joined(night: Night):
    await rob(night)
    night.opens("DW-SON")
    night.understands("amma", Intent.THEFT_REPORT, amounts=(77_000,), on_behalf_of_other=True)
    night.matches = 0
    await night.writes("m2", "amma", "DW-SON")
    assert night.compared == [], "the amounts disagree, so there is nothing to ask the model"


async def test_a_message_read_by_key_words_is_read_again_by_a_model(night: Night):
    """The first look had no model. The second has one, and it understands that no one stole."""
    night.understands("my money is gone", Intent.THEFT_REPORT, read_by="rules")
    await rob(night)
    assert await night.asked("REQUEST_FREEZE"), "a clear theft starts at once all the same"
    await night.answers("REQUEST_FREEZE", ACCEPTED)
    slip = StoryType.NOT_THEFT
    night.understands("my money is gone", Intent.QUESTION, story=slip, read_by="model")
    await night.minutes_pass(3)
    assert "Read the message again, now with a language model" in [
        step.title for step in await night.record()
    ]
    assert await night.asked("RELEASE_FREEZE"), "so our freeze is lifted again"


def frozen(night: Night, amount: int) -> None:
    """Yesterday a bank froze the newest payment in the thief's account."""
    held = Freeze("held", THIEF, amount, FreezeKind.PERMANENT, FreezeStatus.ACTIVE)
    night.accounts[THIEF] = replace(night.accounts[THIEF], freezes=(held,))


async def sold_something(
    night: Night, paper_amount: int, kind: str = "INVOICE", warnings: tuple[str, ...] = ()
) -> None:
    """The owner says it was a first sale and sends an invoice."""
    night.pays("BC-BUYER", THIEF, 30_000, minutes_ago=400)
    frozen(night, 30_000)
    night.understands("I sold my bike", Intent.RELEASE_REQUEST, money_source="SALE")
    await night.writes("m1", "I sold my bike", THIEF)
    await night.says("SOURCE_OF_MONEY", "I sold my bike", "ST-1")
    assert not night.closed, "before we refuse, the owner may prove the sale"
    night.files["F-1"] = FileFacts(
        kind, True, "A paper.", amounts=(paper_amount,), warnings=warnings
    )
    await night.answers(
        "ASK_CALLER",
        {"status": "AVAILABLE", "evidence_id": "ST-2", "text": "here",
         "attachments": [{"id": "F-1", "name": "invoice.pdf"}]},
        info="PAYMENT_PROOF",
    )  # fmt: skip


async def test_an_honest_first_sale_can_be_proven_with_an_invoice(night: Night):
    await sold_something(night, paper_amount=30_000)
    assert await night.asked("RELEASE_FREEZE")


@pytest.mark.parametrize("kind", ["RECEIPT", "SMS", "POLICE_REPORT", "OTHER"])
async def test_a_receipt_for_the_frozen_payment_is_no_reason_to_release_it(night: Night, kind: str):
    """A thief has the transfer's receipt too. It shows that money came, not why."""
    await sold_something(night, paper_amount=30_000, kind=kind)
    assert not await night.asked("RELEASE_FREEZE")
    assert any("not why" in doubt for doubt in (await night.case()).unsure)


async def test_an_invoice_that_looks_altered_proves_nothing(night: Night):
    await sold_something(night, paper_amount=30_000, warnings=("LOOKS_ALTERED",))
    assert not await night.asked("RELEASE_FREEZE")


async def test_an_invoice_about_another_amount_proves_nothing(night: Night):
    await sold_something(night, paper_amount=12_000)
    assert not await night.asked("RELEASE_FREEZE")
    assert night.closed["case-1"]["outcome"] == "RELEASE_REFUSED"


async def test_a_reason_we_have_never_seen_does_not_break_the_case(night: Night):
    await rob(night)
    await night.answers("REQUEST_FREEZE", {"status": "REJECTED", "reason": "SOMETHING_NEW"})
    titles = [step.title for step in await night.record()]
    assert any("refused to freeze" in title for title in titles)


# --- A large theft into a bank that wants a police report ------------------------------------

NEON_THIEF = "NB-THIEF"


async def frozen_for_now(night: Night) -> None:
    """50,000 Tk are held by a temporary freeze that began this minute."""
    night.opens(NEON_THIEF)
    await rob(night, NEON_THIEF, 50_000)
    assert not await night.asked("REQUEST_FREEZE"), "this bank wants the caller's statement first"
    await night.says("HOW_IT_HAPPENED", "he had my code", "ST-1")
    accepted = {"status": "ACCEPTED", "kind": "TEMPORARY", "freeze_id": "freeze-1"}
    await night.answers("REQUEST_FREEZE", accepted)
    await night.answers("ASK_CALLER", {"status": "LATER"}, info="POLICE_REPORT")


async def police_report_arrives(
    night: Night, amount: int | None = 50_000, ref: str | None = None
) -> None:
    """The caller sends the police report some time after we asked for it.

    It names the disputed payment, unless the test gives another one, or "" for none at all.
    """
    disputed = (await night.case()).disputed_transfer
    refs = (disputed,) if ref is None else (ref,) if ref else ()
    amounts = (amount,) if amount else ()
    night.files["F-1"] = FileFacts("POLICE_REPORT", True, "A police report.", refs, (), amounts)
    await night.event(
        "CALLER_UPDATE", message_id="m1", info="POLICE_REPORT", evidence_id="ST-9", text="here",
        attachments=[{"id": "F-1", "name": "gd.pdf"}],
    )  # fmt: skip


async def test_the_police_report_makes_a_temporary_freeze_permanent(night: Night):
    """Seen live: the report was read but forgotten, because the changed state was not saved."""
    await frozen_for_now(night)
    await police_report_arrives(night)
    request = (await night.asked("CONFIRM_FREEZE"))[0].params
    assert request["freeze_id"] == "freeze-1"
    assert "F-1" in request["evidence"]


async def test_a_police_report_about_another_amount_is_not_used(night: Night):
    await frozen_for_now(night)
    await police_report_arrives(night, amount=9_000)
    assert not await night.asked("CONFIRM_FREEZE")


@pytest.mark.parametrize(
    ("amount", "ref"),
    [(None, None), (50_000, ""), (50_000, "TX-OTHER")],
    ids=["no amount", "no transaction", "another transaction"],
)
async def test_a_police_report_must_name_the_payment_and_its_amount(
    night: Night, amount: int | None, ref: str | None
):
    """Half a report could be about any payment of the same size."""
    await frozen_for_now(night)
    await police_report_arrives(night, amount, ref)
    assert not await night.asked("CONFIRM_FREEZE")


async def test_a_temporary_freeze_is_renewed_long_before_it_ends(night: Night):
    """Seen live: a bank's paper says 30 minutes, its system ends the freeze after 20."""
    await frozen_for_now(night)
    await night.minutes_pass(5)
    assert not await night.asked("REQUEST_FREEZE")
    await night.minutes_pass(5)
    assert len(await night.asked("REQUEST_FREEZE")) == 1, "ten minutes in, ask for more time"


async def test_we_believe_the_banks_system_over_its_paper(night: Night):
    await frozen_for_now(night)
    night.now = night.now.replace(minute=night.now.minute + 20)
    await night.event("FREEZE_LAPSED", freeze_id="freeze-1", at=night.now.isoformat())
    titles = [step.title for step in await night.record()]
    assert "NEON's temporary freezes really last 20 minutes" in titles


async def test_a_refused_confirmation_is_not_repeated_but_a_new_rule_gets_a_new_try(night: Night):
    """The same request would only be refused again. It must not use up the tries either."""
    await frozen_for_now(night)
    await police_report_arrives(night)
    old = (await night.asked("CONFIRM_FREEZE"))[0].params["basis"]
    await night.answers("CONFIRM_FREEZE", {"status": "REJECTED", "reason": "BASIS_INVALID"})
    await night.minutes_pass(2)
    assert not await night.asked("CONFIRM_FREEZE"), "nothing has changed yet"
    document = {"id": "RULE-NEON-REPLACED", "title": "New rule", "body": "text", "attachment": None}
    await night.event(
        "RULE_CHANGE", bank="NEON", withdrawn=old, freezes_under_review=["freeze-1"],
        document=document,
    )  # fmt: skip
    await night.minutes_pass(2)
    bases = [a.params["basis"] for a in await night.asked("CONFIRM_FREEZE")]
    assert bases == ["RULE-NEON-REPLACED"]


async def test_what_we_learned_about_a_bank_survives_a_restart(night: Night):
    """Its paper says 30 minutes, its system said 20. After a restart we still know better."""
    await frozen_for_now(night)
    began = night.now
    await night.minutes_pass(20)
    await night.event("FREEZE_LAPSED", freeze_id="freeze-1", at=night.now.isoformat())
    night.restart()
    await night.minutes_pass(1)
    accepted = {"status": "ACCEPTED", "kind": "TEMPORARY", "freeze_id": "freeze-2"}
    await night.answers("REQUEST_FREEZE", accepted)
    async with night.db.transaction() as session:
        freezes = {
            f.freeze_id: f
            for f in await session.scalars(
                select(FreezeRecord).where(FreezeRecord.run_id == night.run.id)
            )
        }
    assert began < night.now
    second = freezes["freeze-2"]
    assert second.expires_at - second.created_at == timedelta(minutes=20)


async def test_every_case_is_closed_honestly_before_the_night_ends(night: Night):
    await frozen_for_now(night)
    while not night.closed:
        await night.minutes_pass(4)
    assert night.closed["case-1"]["outcome"] == "LOST", "a temporary freeze saves nothing for good"
    assert any("temporary freeze" in text for text in (await night.case()).unsure)


async def test_a_report_sent_with_the_first_message_is_compared_as_well(night: Night):
    night.opens(NEON_THIEF)
    night.files["F-0"] = FileFacts("POLICE_REPORT", True, "A police report.", amounts=(9_000,))
    ref = night.pays(VICTIM, NEON_THIEF, 50_000, minutes_ago=5)
    await night.writes("m1", "my money is gone", VICTIM, ref, files=("F-0",))
    case = await night.case()
    assert case.state["report_file_ok"] == [], "it speaks of another amount"


async def test_a_receipt_is_not_taken_for_a_police_report(night: Night):
    await frozen_for_now(night)
    night.files["F-1"] = FileFacts("RECEIPT", True, "A receipt.", amounts=(50_000,))
    await night.event(
        "CALLER_UPDATE", message_id="m1", info="POLICE_REPORT", evidence_id="ST-9", text="here",
        attachments=[{"id": "F-1", "name": "receipt.pdf"}],
    )  # fmt: skip
    assert not await night.asked("CONFIRM_FREEZE")
