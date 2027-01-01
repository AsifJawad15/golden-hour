"""The case workflow, told as short stories.

The workflow and the database are real. The test moves the clock and plays the banks, so
every story takes a fraction of a second and always ends the same way.
"""

from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import replace
from datetime import date

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.application.ports import FileFacts, StoryOpinion
from app.domain.models import Intent, MonthTotals, StoryType
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import (
    BankTenant,
    Base,
    Case,
    CaseAccount,
    Correction,
    FreezeRecord,
    User,
)
from tests.recovery.harness import SERVER
from tests.support.night import Night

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
    """A night on which somebody was robbed of 20,000 Tk five minutes ago."""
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


async def police_report_arrives(night: Night, amount: int = 50_000) -> None:
    """The caller sends the police report some time after we asked for it."""
    night.files["F-1"] = FileFacts("POLICE_REPORT", True, "A police report.", amounts=(amount,))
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
