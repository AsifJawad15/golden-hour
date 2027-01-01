"""The client keeps the promises of `application.ports.City`, whatever the city answers."""

import asyncio
import time
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.application.ports import BankTimeout, BankUnavailable, CityError
from app.domain.models import Bank
from app.infrastructure.city.client import CityClient
from app.infrastructure.city.limiter import RateLimiter
from app.infrastructure.city.mapping import phone_fingerprint
from tests.support.fake_city import DOWN, KEY, LOST, SILENT, STARTS_AT, FakeCity, FakeRun

ASK = {"type": "ASK_CALLER", "info": "RECIPIENT"}


@pytest.fixture
def city() -> FakeCity:
    """A city where everything works."""
    return FakeCity()


@pytest.fixture
def run(city: FakeCity) -> FakeRun:
    """A run whose banks have not connected yet; look-ups and cases work already."""
    return city.start_run()


@pytest.fixture
async def client(city: FakeCity) -> AsyncIterator[CityClient]:
    """The real client, talking to the fake city."""
    client = CityClient("http://city.test", KEY, "salt", transport=httpx.ASGITransport(city.app))
    yield client
    await client.close()


def _client_that_gets(answer: Any) -> CityClient:
    """A client whose requests are all answered by one function."""
    return CityClient("http://city.test", KEY, "salt", transport=httpx.MockTransport(answer))


def _full_account(**changes: Any) -> dict[str, Any]:
    """An account at a connected bank, as the city sends it."""
    return {
        "account_id": "BC-1",
        "bank": "BCB",
        "view": "FULL",
        "type": "STUDENT",
        "opened": "2024-03-11",
        "monthly": [{"month": "2027-01", "in": 10, "out": 20, "count": 3}],
        "customer_id": "C-1",
        "owner": "Somebody",
        "phone": "01XXX-220871",
        "sim_changed": None,
        "balance": 3983,
        "freezes": [],
    } | changes


# --- Look-ups ---


async def test_an_account_never_carries_its_phone_number(
    client: CityClient, city: FakeCity, run: FakeRun
) -> None:
    city.accounts["BC-1"] = _full_account()
    account = await client.account("R-1", "BC-1")
    assert account is not None
    assert account.connected
    assert account.monthly[0].money_out == 20
    assert "220871" not in repr(account)


def test_the_same_phone_gives_the_same_fingerprint() -> None:
    assert phone_fingerprint("+88 01712-345678", "s") == phone_fingerprint("01712345678", "s")
    assert phone_fingerprint("01712345678", "s") != phone_fingerprint("01712345679", "s")
    assert phone_fingerprint("01712345678", "s") != phone_fingerprint("01712345678", "other")


async def test_an_account_at_a_bank_that_has_not_joined_has_basic_facts_only(
    client: CityClient, city: FakeCity, run: FakeRun
) -> None:
    full = _full_account(view="LIMITED", bank="SKY", own_freezes=[])
    private = ("customer_id", "owner", "phone", "sim_changed", "balance", "freezes")
    city.accounts["SK-1"] = {k: v for k, v in full.items() if k not in private}
    account = await client.account("R-1", "SK-1")
    assert account is not None
    assert (account.connected, account.bank) == (False, Bank.SKY)
    assert (account.owner, account.balance, account.phone_fingerprint) == (None, None, None)


async def test_something_that_does_not_exist_is_none_but_a_missing_run_is_an_error(
    client: CityClient, run: FakeRun
) -> None:
    assert await client.account("R-1", "NO-1") is None
    assert await client.transfer("R-1", "TX-0") is None
    assert await client.freeze("R-1", "FZ-0") is None
    assert await client.action("R-1", "A-0") is None
    with pytest.raises(CityError, match="RUN_NOT_FOUND"):
        await client.account("R-9", "NO-1")


async def test_transfers_are_read_page_by_page_until_the_time_asked_for(
    client: CityClient, city: FakeCity, run: FakeRun
) -> None:
    city.transfers["BC-1"] = [
        {
            "ref": f"TX-{i}",
            # Two transfers a minute, so the edge of a page falls inside a minute.
            "at": (STARTS_AT - timedelta(minutes=i // 2)).isoformat(),
            "dir": "OUT",
            "amount": 5,
            "other_bank": "CASH",
            "other": "CASH",
            "memo": "",
        }
        for i in range(700)
    ]
    newest = await client.account_transfers("R-1", "BC-1")
    assert len(newest) == 200
    since = STARTS_AT - timedelta(minutes=250)
    everything = await client.account_transfers("R-1", "BC-1", since=since)
    assert [t.ref for t in everything] == [f"TX-{i}" for i in range(502)]
    assert everything[0].other == "CASH"


async def test_a_look_up_survives_a_few_failures(
    client: CityClient, city: FakeCity, run: FakeRun
) -> None:
    city.accounts["BC-1"] = _full_account()
    city.failing_lookups.extend([503, 500, 429])
    assert await client.account("R-1", "BC-1") is not None


async def test_documents_come_from_all_pages(client: CityClient, city: FakeCity) -> None:
    city.documents = [{"id": f"D-{i}"} for i in range(120)]
    assert [d["id"] for d in await client.documents()] == [f"D-{i}" for i in range(120)]


async def test_an_id_from_a_message_cannot_reach_another_address() -> None:
    asked: list[bytes] = []

    def answer(request: httpx.Request) -> httpx.Response:
        """The city's side of this test."""
        asked.append(request.url.raw_path)
        return httpx.Response(404, json={"error": "TRANSFER_NOT_FOUND", "message": ""})

    client = _client_that_gets(answer)
    assert await client.transfer("R-1", "../../documents?x=1") is None
    assert asked == [b"/v1/runs/R-1/transfers/..%2F..%2Fdocuments%3Fx%3D1"]


# --- Cases ---


async def test_opening_the_same_case_twice_gives_the_same_case(
    client: CityClient, run: FakeRun
) -> None:
    first = await client.open_case("R-1", ["MSG-1"])
    assert await client.open_case("R-1", ["MSG-1", "MSG-2"]) == first
    assert run.cases[first]["message_ids"] == ["MSG-1", "MSG-2"]


async def test_adding_a_message_twice_is_fine_but_not_to_another_case(
    client: CityClient, run: FakeRun
) -> None:
    first = await client.open_case("R-1", ["MSG-1"])
    second = await client.open_case("R-1", ["MSG-2"])
    await client.add_message("R-1", first, "MSG-1")
    with pytest.raises(CityError, match="MESSAGE_IN_CASE"):
        await client.add_message("R-1", second, "MSG-1")


async def test_closing_counts_as_done_when_only_the_answer_was_lost() -> None:
    answers = [httpx.ReadTimeout("no answer"), 409]

    def answer(request: httpx.Request) -> httpx.Response:
        """The city's side of this test."""
        now = answers.pop(0)
        if isinstance(now, Exception):
            raise now
        return httpx.Response(now, json={"error": "CASE_CLOSED", "message": ""})

    await _client_that_gets(answer).close_case("R-1", "K-1", "LOST", "a", "b", [])


async def test_closing_a_closed_case_is_an_error(client: CityClient, run: FakeRun) -> None:
    case = await client.open_case("R-1", ["MSG-1"])
    await client.close_case("R-1", case, "LOST", "a", "b", [])
    with pytest.raises(CityError, match="CASE_CLOSED"):
        await client.close_case("R-1", case, "LOST", "a", "b", [])


# --- Actions ---


async def test_the_exception_says_whether_an_action_may_have_happened(
    client: CityClient, city: FakeCity, run: FakeRun
) -> None:
    case = await client.open_case("R-1", ["MSG-1"])
    city.faults.extend([DOWN, LOST, SILENT])
    with pytest.raises(BankUnavailable):
        await client.start_action("R-1", case, ASK, "k")
    with pytest.raises(BankTimeout):
        await client.start_action("R-1", case, ASK, "k")
    with pytest.raises(BankTimeout):
        await client.start_action("R-1", case, ASK, "k")
    assert len(run.actions) == 1
    started = await client.start_action("R-1", case, ASK, "k")  # the bank knows the key
    assert started.action_id == "A-1"
    assert started.ready_at > STARTS_AT


async def test_an_action_is_sent_only_once_when_no_answer_comes() -> None:
    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        """The city's side of this test."""
        sent.append(request)
        raise httpx.ReadTimeout("no answer")

    with pytest.raises(BankTimeout):
        await _client_that_gets(answer).start_action("R-1", "K-1", ASK, "k")
    assert len(sent) == 1


async def test_an_action_that_never_left_did_not_happen() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        """The city's side of this test."""
        raise httpx.ConnectError("refused")

    with pytest.raises(BankUnavailable):
        await _client_that_gets(answer).start_action("R-1", "K-1", ASK, "k")


async def test_slow_down_is_obeyed_and_tried_again() -> None:
    answers = [429, 202]

    def answer(request: httpx.Request) -> httpx.Response:
        """The city's side of this test."""
        ok = {"action_id": "A-1", "ready_at": "2027-01-01T23:00:00+06:00"}
        status = answers.pop(0)
        return httpx.Response(status, json=ok if status == 202 else {"error": "SLOW_DOWN"})

    started = await _client_that_gets(answer).start_action("R-1", "K-1", ASK, "k")
    assert started.action_id == "A-1"


# --- The limit of 10 requests a second ---


async def test_never_more_than_the_limit_in_any_window() -> None:
    limiter = RateLimiter(limit=5, window=0.2)
    times: list[float] = []

    async def ask() -> None:
        """One request that waits for its turn and notes when it got it."""
        await limiter.wait()
        times.append(time.monotonic())

    await asyncio.gather(*(ask() for _ in range(18)))
    times.sort()
    for first, sixth in zip(times, times[5:], strict=False):
        assert sixth - first >= 0.18


async def test_a_freeze_goes_ahead_of_waiting_look_ups() -> None:
    limiter = RateLimiter(limit=1, window=0.05)
    order: list[str] = []

    async def ask(name: str, urgent: bool) -> None:
        """One request that waits for its turn and notes when it got it."""
        await limiter.wait(urgent=urgent)
        order.append(name)

    await limiter.wait()
    look_ups = [asyncio.create_task(ask("look-up", False)) for _ in range(5)]
    await asyncio.sleep(0.01)
    await asyncio.gather(*look_ups, ask("freeze", True))
    assert order[0] == "freeze"
