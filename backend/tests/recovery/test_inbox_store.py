"""Every event is stored once, in the right run."""

import asyncio

import pytest

from app.infrastructure.db.tables import InboxEvent, Run
from app.workers.inbox_store import InvalidEvent
from tests.recovery.harness import World

# One event loop for all tests here, so they can share their database connections.
pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_the_same_event_twice_is_stored_once(world: World) -> None:
    event = world.city.start_run().events[0]
    first = await world.store.store(event)
    again = await world.store.store(dict(reversed(event.items())))
    assert (first.is_new, again.is_new) == (True, False)
    assert first.run_id == again.run_id
    assert await world.count(InboxEvent) == 1


async def test_a_reused_run_name_starts_a_new_run(world: World) -> None:
    old = await world.store.store_all(world.city.start_run("R-1").events)
    new = await world.store.store_all(world.city.start_run("R-1").events)
    assert {s.run_id for s in old}.isdisjoint({s.run_id for s in new})
    assert all(s.is_new for s in new)
    assert await world.count(Run, Run.status == "ENDED") == 1
    assert await world.count(Run, Run.status == "JOINING") == 1


async def test_a_reused_name_is_noticed_when_the_second_event_comes_first(world: World) -> None:
    await world.store.store_all(world.city.start_run("R-1").events)
    events = world.city.start_run("R-1").events
    stored = await world.store.store_all([events[1], events[0]])
    assert stored[0].run_id == stored[1].run_id
    assert await world.count(Run) == 2


async def test_two_first_events_at_the_same_moment_make_one_run(world: World) -> None:
    events = world.city.start_run(banks=("BCB", "DOEL", "NEON", "OHB", "SKY")).events
    stored = await asyncio.gather(*(world.store.store(e) for e in events for _ in range(3)))
    assert len({s.run_id for s in stored}) == 1
    assert sum(s.is_new for s in stored) == 5
    assert await world.count(Run) == 1


async def test_a_phone_number_in_a_message_is_never_stored(world: World) -> None:
    event = world.city.message(world.city.start_run(), "MSG-1", "call me: ০১৭১২-৩৪৫৬৭৮ \x00")
    await world.store.store(event)
    [stored] = await world.events()
    assert stored.payload["text"] == "call me: [phone] "


async def test_an_event_without_a_number_is_refused(world: World) -> None:
    with pytest.raises(InvalidEvent):
        await world.store.store({"run_id": "R-1", "kind": "MESSAGE"})
