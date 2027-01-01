"""From the city's request to the workflow: the endpoint and the dispatcher together."""

import time
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.api.events import MAX_BODY_BYTES, create_events_router
from app.infrastructure.db.tables import InboxEvent, Run
from tests.recovery.harness import World, shared_database, world
from tests.support.fake_city import KEY, SILENT

__all__ = ["shared_database", "world"]  # fixtures

# One event loop for all tests here, so they can share their database connections.
pytestmark = pytest.mark.asyncio(loop_scope="session")

GOOD = {"Authorization": f"Bearer {KEY}"}


@pytest_asyncio.fixture(loop_scope="session")
async def endpoint(world: World) -> AsyncIterator[httpx.AsyncClient]:
    """Our event address, as the city sees it."""
    app = FastAPI()

    def wake() -> None:
        """Passes the wake-up on when our service is running."""
        if world.supervisor:
            world.supervisor.wake_inbox()

    app.include_router(create_events_router(world.store, KEY, wake))
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://us.test") as client:
        yield client


# --- The endpoint ---


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": KEY}, {"X-Key": KEY}]
)
async def test_without_the_right_key_nothing_is_stored(
    world: World, endpoint: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    event = world.city.start_run().events[0]
    answer = await endpoint.post("/events", json=event, headers=headers)
    assert answer.status_code == 401
    assert await world.count(InboxEvent) == 0


async def test_without_a_key_of_our_own_nobody_gets_in(world: World) -> None:
    app = FastAPI()
    app.include_router(create_events_router(world.store, "", lambda: None))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://us.test"
    ) as client:
        answer = await client.post("/events", json={}, headers={"Authorization": "Bearer "})
    assert answer.status_code == 401


@pytest.mark.parametrize("address", ["/events", "/events/"])
async def test_a_connection_check_is_answered_and_not_stored(
    world: World, endpoint: httpx.AsyncClient, address: str
) -> None:
    check = {"run_id": "R-0", "n": 0, "kind": "CONNECTION_CHECK", "at": "2027-01-01T18:00:00+06:00"}
    answer = await endpoint.post(address, json=check, headers=GOOD)
    assert (answer.status_code, answer.json()) == (200, {})
    assert await world.count(Run) == 0


async def test_an_unknown_kind_is_stored_too(world: World, endpoint: httpx.AsyncClient) -> None:
    event = world.city.emit(world.city.start_run(), "SOMETHING_NEW", x=1)
    assert (await endpoint.post("/events", json=event, headers=GOOD)).status_code == 200
    assert await world.count(InboxEvent, InboxEvent.kind == "SOMETHING_NEW") == 1


@pytest.mark.parametrize(
    ("body", "status"),
    [(b"{", 400), (b"[]", 400), (b'{"kind": "MESSAGE"}', 400), (b"x" * (MAX_BODY_BYTES + 1), 413)],
)
async def test_a_body_that_is_no_event_is_refused(
    endpoint: httpx.AsyncClient, body: bytes, status: int
) -> None:
    assert (await endpoint.post("/events", content=body, headers=GOOD)).status_code == status


async def test_the_answer_does_not_wait_for_the_work(
    world: World, endpoint: httpx.AsyncClient
) -> None:
    run = await world.running()
    event = world.city.message(run, "MSG-1")
    world.handler.slow[event["n"]] = 60
    started = time.monotonic()
    answer = await endpoint.post("/events", json=event, headers=GOOD)
    assert answer.status_code == 200
    assert time.monotonic() - started < 5  # the city's limit


# --- Handling ---


async def test_a_run_goes_from_joining_to_its_first_message(world: World) -> None:
    run = await world.running()
    assert run.connected == ["BCB", "NEON"]
    world.city.message(run, "MSG-1")
    await world.until(
        lambda: world.count(InboxEvent, InboxEvent.status == "DONE", InboxEvent.n == 4)
    )
    kinds = [kind for kind, _ in world.handler.events]
    assert kinds == ["BANK_JOINED", "BANK_JOINED", "RUN_STARTED", "MESSAGE"]
    joined = await world.events(InboxEvent.kind == "BANK_JOINED")
    assert {event.payload["token"] for event in joined} == {"[used]"}


async def test_an_event_sent_three_times_is_handled_once(
    world: World, endpoint: httpx.AsyncClient
) -> None:
    run = await world.running()
    event = world.city.message(run, "MSG-1")
    for _ in range(3):
        assert (await endpoint.post("/events", json=event, headers=GOOD)).status_code == 200
    await world.until(
        lambda: world.count(InboxEvent, InboxEvent.status == "DONE", InboxEvent.n == 4)
    )
    assert world.handler.events.count(("MESSAGE", 4)) == 1


async def test_a_message_that_comes_before_the_start_waits_for_the_clock(world: World) -> None:
    run = world.city.start_run()
    joins = list(run.events)
    message = world.city.message(run, "MSG-1")
    await world.store.store(message)
    await world.start()
    await world.store.store_all(joins)
    world.deliver_events(run)
    await world.until(
        lambda: world.count(InboxEvent, InboxEvent.status == "DONE", InboxEvent.n == 3)
    )
    kinds = [kind for kind, _ in world.handler.events]
    assert kinds.index("RUN_STARTED") < kinds.index("MESSAGE")


async def test_an_event_that_fails_twice_is_handled_the_third_time(world: World) -> None:
    run = await world.running()
    world.handler.failures[4] = 2
    world.city.message(run, "MSG-1")
    await world.until(
        lambda: world.count(InboxEvent, InboxEvent.status == "DONE", InboxEvent.n == 4)
    )
    [event] = await world.events(InboxEvent.n == 4)
    assert (event.attempts, event.error) == (3, None)


async def test_an_event_that_always_fails_is_put_aside_and_blocks_nothing(world: World) -> None:
    run = await world.running()
    world.handler.failures[4] = 99
    world.city.message(run, "MSG-1")
    world.city.message(run, "MSG-2")
    await world.until(lambda: world.count(InboxEvent, InboxEvent.status == "FAILED"))
    [failed] = await world.events(InboxEvent.status == "FAILED")
    assert (failed.n, failed.attempts) == (4, 3)
    assert failed.error == "RuntimeError: the model is tired"
    assert ("MESSAGE", 5) in world.handler.events


async def test_slow_messages_do_not_hold_up_a_result(world: World) -> None:
    run = await world.running()
    case = await world.open_case(run)
    for i in range(10):
        event = world.city.message(run, f"MSG-{i + 10}")
        world.handler.slow[event["n"]] = 30
    await world.until_action(await world.request_freeze(case), "DONE")


async def test_a_result_that_comes_before_the_answer_to_its_request_waits(world: World) -> None:
    """The bank does not answer, and its result is faster than our question about it."""
    world.city.shows_silent_actions = False
    world.city.minutes["REQUEST_FREEZE"] = 0
    run = await world.running()
    world.city.faults.append(SILENT)
    freeze = await world.request_freeze(await world.open_case(run))
    await world.until_action(freeze, "DONE")
    await world.until(
        lambda: world.count(
            InboxEvent, InboxEvent.kind == "ACTION_RESULT", InboxEvent.status == "DONE"
        )
    )
    assert world.city.freeze_requests(run) == 1


async def test_a_missing_event_is_noticed_and_fetched(world: World) -> None:
    run = await world.running()
    missing = world.city.message(run, "MSG-1")
    world._delivered.add((id(run), missing["n"]))  # the city believes that we have it
    world.city.message(run, "MSG-2")
    await world.until(
        lambda: world.count(InboxEvent, InboxEvent.status == "DONE", InboxEvent.n == missing["n"])
    )


async def test_the_workflow_gets_regular_turns_until_the_run_ends(world: World) -> None:
    run = await world.running()

    async def ticked() -> bool:
        """Has the workflow had two turns?"""
        return world.handler.ticks >= 2

    await world.until(ticked)
    world.city.end_run(run)
    await world.until(lambda: world.count(Run, Run.status == "ENDED"))
    assert ("RUN_ENDED", 4) in world.handler.events


async def test_health_shows_the_queue_and_every_loop(world: World) -> None:
    run = await world.running()
    world.handler.slow[4] = 30
    world.city.message(run, "MSG-1")
    await world.until(lambda: world.is_handling(4))
    health = await world.supervisor.health()
    assert health["ok"]
    assert health["queue_depth"] == 1
    assert set(health["loops"]) == {"inbox", "outbox", "catch_up", "ticker"}


async def test_a_loop_that_crashes_is_started_again(world: World) -> None:
    run = world.city.start_run()
    await world.store.store_all(run.events)
    await world.start()
    crashes = 1
    step = world.supervisor._inbox.step

    async def crash_once() -> None:
        """The first pass fails, all others work."""
        nonlocal crashes
        if crashes:
            crashes -= 1
            raise RuntimeError("out of luck")
        await step()

    world.supervisor._inbox.step = crash_once
    await world.until(lambda: world.count(Run, Run.status != "ENDED"))

    async def restarted() -> bool:
        """Does the health snapshot show the restart?"""
        return (await world.supervisor.health())["loops"]["inbox"]["restarts"] == 1

    await world.until(restarted)
    await world.until(
        lambda: world.count(InboxEvent, InboxEvent.status == "DONE", InboxEvent.n == 2)
    )
