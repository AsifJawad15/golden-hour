"""The small decisions inside the workers, without a database."""

from datetime import UTC, datetime, timedelta

import pytest

from app.workers.catch_up import last_before_hole
from app.workers.clock import CityClock
from app.workers.inbox_store import content_hash
from app.workers.outbox import find_request
from app.workers.ticker import seconds_between_ticks
from tests.support.fake_city import STARTS_AT


def test_the_same_number_written_differently_is_the_same_content() -> None:
    assert content_hash({"seconds": 1.0, "a": [2.0]}) == content_hash({"a": [2], "seconds": 1})
    assert content_hash({"a": 1}) != content_hash({"a": 2})


@pytest.mark.parametrize(
    ("numbers", "last"), [([], None), ([1, 2, 3], None), ([2, 3], 0), ([1, 2, 4, 6], 2)]
)
def test_a_hole_in_the_numbers_is_found(numbers: list[int], last: int | None) -> None:
    assert last_before_hole(numbers) == last


def test_city_time_and_real_time_convert_both_ways() -> None:
    real = datetime(2027, 1, 1, 3, 0, tzinfo=UTC)
    clock = CityClock(STARTS_AT, STARTS_AT + timedelta(minutes=65), real, 9)
    later = real + timedelta(seconds=90)
    assert clock.city_time_at(later) == STARTS_AT + timedelta(minutes=10)
    assert clock.real_time_at(STARTS_AT + timedelta(minutes=10)) == later
    assert clock.real_duration(0.5) == timedelta(seconds=4.5)


@pytest.mark.parametrize(("speed", "pause"), [(0, 0.5), (1, 0.5), (9, 4.5), (60, 5.0)])
def test_ticks_follow_the_speed_of_the_run(speed: int, pause: float) -> None:
    assert seconds_between_ticks(speed) == pause


def _request(at: str, **changes: object) -> dict[str, object]:
    """One line of the bank's list."""
    asked = {"account_id": "NB-1", "amount": 500, "basis": "DOC", "status": "ACCEPTED"}
    return asked | {"sent_at": f"2027-01-01T{at}:00+06:00"} | changes


def test_a_request_is_ours_only_when_account_amount_and_basis_all_match() -> None:
    ours = {"account_id": "NB-1", "amount": 500, "basis": "DOC", "evidence": []}
    assert find_request([_request("23:00")], ours) is not None
    for other in ({"account_id": "NB-2"}, {"amount": 501}, {"basis": "OLD"}):
        assert find_request([_request("23:00", **other)], ours) is None


def test_a_request_that_belongs_to_another_action_does_not_count_as_ours() -> None:
    ours = {"account_id": "NB-1", "amount": 500, "basis": "DOC"}
    earlier, later = _request("23:00"), _request("23:10")
    assert find_request([earlier], ours, others=1) is None
    assert find_request([later, earlier], ours, others=1) == later
