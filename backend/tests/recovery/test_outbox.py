"""No action is lost, and no freeze is ever asked for twice."""

import asyncio
from typing import Any

import pytest

from app.application.ports import StartedAction
from app.infrastructure.db.tables import OutboxAction
from app.workers.outbox import SENDING
from tests.recovery.harness import World
from tests.support.fake_city import DOWN, LOST, SILENT

# One event loop for all tests here, so they can share their database connections.
pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_a_freeze_is_sent_and_its_result_recorded(world: World) -> None:
    run = await world.running()
    freeze = await world.request_freeze(await world.open_case(run))
    done = await world.until_action(freeze, "DONE")
    assert done.result == {"status": "ACCEPTED", "freeze_id": "FZ-1", "kind": "TEMPORARY"}
    assert done.attempts == 1


async def test_a_bank_that_is_down_is_asked_again_later(world: World) -> None:
    run = await world.running()
    world.city.faults.extend([DOWN, DOWN])
    freeze = await world.request_freeze(await world.open_case(run))
    done = await world.until_action(freeze, "DONE")
    assert done.attempts == 3
    assert world.city.freeze_requests(run) == 1
    assert freeze not in world.handler.changed  # nothing unclear, nothing to react to


async def test_a_freeze_on_its_way_does_not_look_like_a_silent_bank(world: World) -> None:
    """The workflow writes "the bank did not answer" in the case when it sees UNKNOWN."""
    run = await world.running()
    case = await world.open_case(run)
    answer = asyncio.Event()
    send = world.client.start_action

    async def slow_bank(*request: Any) -> StartedAction:
        """Answers only when the test allows it."""
        await answer.wait()
        return await send(*request)

    world.client.start_action = slow_bank
    freeze = await world.request_freeze(case)

    async def is_being_sent() -> bool:
        """Has the request left?"""
        return (await world.action(freeze)).error == SENDING

    await world.until(is_being_sent)
    assert (await world.action(freeze)).status == "QUEUED"
    answer.set()
    assert (await world.until_action(freeze, "DONE")).error is None
    assert freeze not in world.handler.changed


async def test_a_freeze_that_worked_silently_is_found_in_the_case_file(world: World) -> None:
    run = await world.running()
    world.city.faults.append(SILENT)
    freeze = await world.request_freeze(await world.open_case(run))
    done = await world.until_action(freeze, "DONE")
    assert done.city_action_id == "A-1"
    assert done.attempts == 1
    assert world.city.freeze_requests(run) == 1
    assert freeze in world.handler.changed  # it was UNKNOWN for a moment


@pytest.mark.parametrize("knows_keys", [True, False])
async def test_a_silent_freeze_is_found_in_the_banks_list(world: World, knows_keys: bool) -> None:
    """The hard case: no action id anywhere, and a bank that would freeze a second time."""
    world.city.knows_keys = knows_keys
    world.city.shows_silent_actions = False
    world.city.minutes["REQUEST_FREEZE"] = 0
    run = await world.running()
    world.city.faults.append(SILENT)
    freeze = await world.request_freeze(await world.open_case(run))
    done = await world.until_action(freeze, "DONE")
    assert done.result is not None
    assert done.result["freeze_id"] == "FZ-1"
    assert world.city.freeze_requests(run) == 1
    assert done.attempts == 1


async def test_a_silent_freeze_that_is_still_pending_is_not_sent_again(world: World) -> None:
    world.city.knows_keys = False
    world.city.shows_silent_actions = False
    world.city.minutes["REQUEST_FREEZE"] = 1.5
    run = await world.running()
    world.city.faults.append(SILENT)
    freeze = await world.request_freeze(await world.open_case(run))
    done = await world.until_action(freeze, "DONE")
    assert done.result is not None
    assert done.result["status"] == "ACCEPTED"
    assert world.city.freeze_requests(run) == 1


async def test_a_freeze_that_did_not_work_is_sent_again_after_asking(world: World) -> None:
    world.city.knows_keys = False
    run = await world.running()
    world.city.faults.append(LOST)
    freeze = await world.request_freeze(await world.open_case(run))
    done = await world.until_action(freeze, "DONE")
    assert done.attempts == 2
    assert world.city.freeze_requests(run) == 1
    kinds = [action["type"] for action in run.actions.values()]
    assert kinds == ["LIST_REQUESTS", "REQUEST_FREEZE"]


async def test_our_own_lists_do_not_reach_the_workflow(world: World) -> None:
    run = await world.running()
    world.city.faults.append(LOST)
    freeze = await world.request_freeze(await world.open_case(run))
    await world.until_action(freeze, "DONE")
    await asyncio.sleep(0.2)
    assert [kind for kind, _ in world.handler.events].count("ACTION_RESULT") == 1
    assert set(world.handler.changed) == {freeze}


async def test_two_unclear_freezes_in_one_case_are_not_mixed_up(world: World) -> None:
    world.city.knows_keys = False
    run = await world.running()
    case = await world.open_case(run)
    world.city.faults.extend([SILENT, LOST])
    first = await world.request_freeze(case, account="NB-1", key="first")
    second = await world.request_freeze(case, account="NB-2", key="second")
    results = [await world.until_action(action, "DONE") for action in (first, second)]
    assert world.city.freeze_requests(run) == 2
    for action in results:
        assert action.result is not None
        frozen = run.freezes[action.result["freeze_id"]]
        assert frozen["account_id"] == action.params["account_id"]


async def test_another_action_is_repeated_with_the_same_key(world: World) -> None:
    world.city.shows_silent_actions = False
    run = await world.running()
    world.city.faults.append(SILENT)
    case = await world.open_case(run)
    ask = await world.decide(case, "ASK_CALLER", "ask", info="RECIPIENT")
    done = await world.until_action(ask, "DONE")
    assert done.city_action_id == "A-1"
    assert len(run.actions) == 1


async def test_a_refused_action_fails_at_once_and_the_workflow_hears_it(world: World) -> None:
    run = await world.running()
    case = await world.open_case(run)
    await world.client.close_case("R-1", case.city_case_id, "LOST", "a", "b", [])
    freeze = await world.request_freeze(case)
    failed = await world.until_action(freeze, "FAILED")
    assert failed.error == "CASE_CLOSED"
    assert failed.attempts == 1

    async def heard() -> bool:
        """Was the workflow told?"""
        return freeze in world.handler.changed

    await world.until(heard)


async def test_a_result_whose_event_never_comes_is_fetched(world: World) -> None:
    run = await world.running()
    case = await world.open_case(run)
    world._posting.cancel()  # the city sends nothing any more
    freeze = await world.request_freeze(case)
    done = await world.until_action(freeze, "DONE")
    assert done.result is not None
    assert done.result["freeze_id"] == "FZ-1"
    assert freeze in world.handler.changed


async def test_a_phone_number_in_a_result_is_never_stored(world: World) -> None:
    run = await world.running()
    code = await world.decide(await world.open_case(run), "SEND_CODE", "code", account_id="BC-1")
    done = await world.until_action(code, "DONE")
    assert done.result == {"phone": "[phone]", "code": "569847"}


async def test_open_actions_fail_when_the_run_ends(world: World) -> None:
    run = await world.running()
    world.city.minutes["REQUEST_FREEZE"] = 50
    freeze = await world.request_freeze(await world.open_case(run))
    await world.until_action(freeze, "STARTED")
    world.city.end_run(run)
    assert (await world.until_action(freeze, "FAILED")).error == "RUN_FINISHED"
    assert await world.count(OutboxAction, OutboxAction.status == "FAILED") == 1
