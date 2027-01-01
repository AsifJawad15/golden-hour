"""The service can stop at any moment and go on as if nothing had happened."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.infrastructure.db.tables import InboxEvent, OutboxAction, Run
from app.workers.clock import CityClock
from app.workers.outbox import SENDING
from tests.recovery.harness import World
from tests.support.fake_city import SILENT

# One event loop for all tests here, so they can share their database connections.
pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _all_done(world: World) -> bool:
    """Nothing is waiting or failed."""
    return not await world.count(InboxEvent, InboxEvent.status != "DONE")


async def test_events_that_were_being_handled_are_handled_again(world: World) -> None:
    run = await world.running()
    world.handler.slow[4] = 60  # the crash comes in the middle of this message
    world.city.message(run, "MSG-1")
    await world.until(
        lambda: world.count(InboxEvent, InboxEvent.status == "WORKING", InboxEvent.n == 4)
    )
    await world.until(
        lambda: world.count(InboxEvent, InboxEvent.status == "DONE", InboxEvent.n < 4)
    )
    await world.crash()
    assert await world.count(InboxEvent, InboxEvent.status == "WORKING") == 1

    world.handler.slow.clear()
    await world.start()
    await world.until(lambda: _all_done(world))
    assert ("MESSAGE", 4) in world.handler.events


async def test_events_sent_while_we_were_away_are_fetched(world: World) -> None:
    run = await world.running()
    await world.until(lambda: _all_done(world))
    world._posting.cancel()
    await world.stop()
    world.city.message(run, "MSG-1")
    world.city.message(run, "MSG-2")

    await world.start()
    await world.until(
        lambda: world.count(InboxEvent, InboxEvent.status == "DONE", InboxEvent.n == 5)
    )
    assert ("MESSAGE", 4) in world.handler.events


async def test_a_run_that_started_while_we_were_away_has_the_right_clock(world: World) -> None:
    run = world.city.start_run()
    await world.store.store_all(run.events)
    for bank in run.banks:
        await world.client.connect_bank("R-1", bank, run.tokens[bank])
    run.started = datetime.now(UTC) - timedelta(seconds=20)  # 20 city minutes ago

    await world.start()
    await world.until(lambda: world.count(InboxEvent, InboxEvent.kind == "RUN_STARTED"))
    await world.until(lambda: _all_done(world))
    async with world.database.transaction() as session:
        ours = await session.get_one(Run, (await world.events())[0].run_id)
    assert abs(CityClock.of(ours).now() - run.now()) < timedelta(minutes=1.5)


async def test_a_crash_while_sending_a_freeze_does_not_send_a_second_one(world: World) -> None:
    """The city has the freeze, but we died before its answer was written down."""
    world.city.knows_keys = False
    world.city.shows_silent_actions = False
    run = await world.running()
    case = await world.open_case(run)
    await world.stop()
    freeze = await world.request_freeze(case)
    await world.client.start_action(
        "R-1",
        case.city_case_id,
        {"type": "REQUEST_FREEZE", "account_id": "NB-9", "amount": 500, "basis": "DOC"},
        "sent before the crash",
    )
    run.actions["A-1"]["silent"] = True
    async with world.database.transaction() as session:
        await session.execute(
            update(OutboxAction)
            .where(OutboxAction.id == freeze)
            .values(
                error=SENDING,
                attempts=1,
                next_attempt_at=datetime.now(UTC) + timedelta(minutes=5),
            )
        )

    await world.start()
    await world.until_action(freeze, "DONE")
    assert world.city.freeze_requests(run) == 1
    assert freeze in world.handler.changed


async def test_the_workflow_hears_again_what_changed_before_the_restart(world: World) -> None:
    run = await world.running()
    world.city.faults.append(SILENT)
    freeze = await world.request_freeze(await world.open_case(run))
    await world.until_action(freeze, "DONE")
    await world.stop()
    world.handler.changed.clear()
    await world.start()

    async def heard() -> bool:
        """Was the workflow told?"""
        return freeze in world.handler.changed

    await world.until(heard)


async def test_a_run_the_city_has_forgotten_is_closed(world: World) -> None:
    await world.store.store_all(world.city.start_run().events)
    world.city.runs.clear()
    await world.start()
    await world.until(lambda: world.count(Run, Run.status == "ENDED"))


async def test_a_city_that_restarted_with_the_same_name_gets_its_own_run(world: World) -> None:
    await world.store.store_all(world.city.start_run("R-1").events)
    run = world.city.start_run("R-1")  # a new night, and we heard nothing of its first events
    world._delivered |= {(id(run), 1), (id(run), 2)}
    await world.start()
    world.deliver_events(run)
    await world.until(lambda: world.count(Run, Run.status == "RUNNING"))
    assert await world.count(Run) == 2
    assert await world.count(Run, Run.status == "ENDED") == 1
