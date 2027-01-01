"""One case, several readers: what a shared case shows to each bank and to the admin."""

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI

from tests.integration.test_portal_world import World, fresh_world, running_portal
from tests.support.sample_data import (
    OTHER_VICTIM,
    OTHER_VICTIM_NAME,
    SECOND_SUSPECT,
    SHOP,
    SHOP_NAME,
    SUSPECT,
    SUSPECT_NAME,
    UNCLEAR_ACCOUNT,
    VICTIM,
    VICTIM_NAME,
    VICTIM_WORDS,
    WALLET_VICTIM,
    WALLET_VICTIM_NAME,
    WALLET_VICTIM_WORDS,
)

# What belongs to which bank. Nobody else may ever receive it, in any answer.
SECRETS = {
    "BCB": [VICTIM, UNCLEAR_ACCOUNT, VICTIM_NAME, VICTIM_WORDS[:30]],
    "NEON": [SUSPECT, SHOP, SUSPECT_NAME, SHOP_NAME, "12 people paid in", "SIM changed"],
    "DOEL": [SECOND_SUSPECT, WALLET_VICTIM, WALLET_VICTIM_NAME, WALLET_VICTIM_WORDS[:30]],
    "OHB": [OTHER_VICTIM, OTHER_VICTIM_NAME],
}
CUSTOMER_NAMES = [VICTIM_NAME, SUSPECT_NAME, SHOP_NAME, OTHER_VICTIM_NAME, WALLET_VICTIM_NAME]


pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def portal() -> AsyncIterator[FastAPI]:
    """The running app, shared by the tests in this file."""
    async with running_portal() as app:
        yield app


@pytest_asyncio.fixture(loop_scope="module")
async def world(portal: FastAPI) -> AsyncIterator[World]:
    """Untouched sample data for each test."""
    async with fresh_world(portal) as fresh:
        yield fresh


def without_own_messages(answer: Any) -> Any:
    """Drop messages the reader may read in full. Their customer can write anything in them,
    also another bank's account id, and the bank that received them has seen it already."""
    if isinstance(answer, dict):
        return {key: without_own_messages(value) for key, value in answer.items()}
    if isinstance(answer, list):
        return [without_own_messages(a) for a in answer if not _is_own_message(a)]
    return answer


def _is_own_message(item: Any) -> bool:
    """A message of the reader's own customer: in a case, or found by the search."""
    if not isinstance(item, dict):
        return False
    return "snippet" in item or ("hidden_reason" in item and item["hidden_reason"] is None)


async def everything(world: World, who: str, area: str) -> str:
    """All that `who` can read anywhere, as one text."""
    async with world.browser(who) as browser:
        cases = await browser.get(f"/api/{area}/cases?limit=100")
        quiet = {str(case) for case in world.data.quiet}  # all alike, and nothing to hide
        paths = [f"cases/{r['id']}" for r in cases.json()["items"] if r["id"] not in quiet]
        paths += ["overview", *(f"search?q={q}" for q in ("a", "1", "TX-9", "sample", "taka"))]
        paths += (
            ["freezes", "documents", "notices"]
            if area == "portal"
            else ["activity?limit=100", "failures", "costs", "banks"]
        )
        answers = [cases, *[await browser.get(f"/api/{area}/{path}") for path in paths]]
    assert all(answer.status_code == 200 for answer in answers)
    readable = [without_own_messages(answer.json()) for answer in answers]
    return json.dumps(readable, ensure_ascii=False)


@pytest.mark.parametrize("reader", ["BCB", "NEON", "DOEL"])
async def test_no_answer_ever_contains_another_banks_secrets(world: World, reader: str) -> None:
    """Reads the whole portal as one bank and looks for anything that belongs to another."""
    text = await everything(world, reader, "portal")
    leaks = [s for bank, secrets in SECRETS.items() if bank != reader for s in secrets if s in text]
    assert leaks == []
    assert all(account in text for account in SECRETS[reader][:2])  # its own, in full


async def test_the_admin_never_reads_names_or_messages(world: World) -> None:
    """Running the service needs the cases, not the customers' identities."""
    text = await everything(world, "admin", "admin")
    assert [name for name in CUSTOMER_NAMES if name in text] == []
    assert [name for name in ("salma", "karim", "nadia", "jamal") if name in text.lower()] == []
    assert VICTIM_WORDS[:30] not in text
    assert WALLET_VICTIM_WORDS[:30] not in text
    assert SUSPECT in text  # but the money can be followed in every case


async def test_the_victims_bank_follows_the_money_with_shortened_accounts(world: World) -> None:
    """The money map keeps its shape, amounts and freezes; only the numbers are shorter."""
    case = await world.get("BCB", f"/api/portal/cases/{world.data.theft}")
    nodes = {node["id"]: node for node in case["money_map"]["nodes"]}
    path = [
        (nodes[e["from"]]["label"], nodes[e["to"]]["label"], e["stolen_amount"])
        for e in case["money_map"]["edges"]
    ]
    assert path == [
        (VICTIM, "NB-••71", 85_000),
        ("NB-••71", "DW-••90", 60_000),
        ("NB-••71", "NB-••55", 5_000),
        ("DW-••90", "Cash", 15_000),
    ]
    assert {n["label"]: n["frozen"] for n in nodes.values() if n["frozen"]} == {
        "NB-••71": 20_000,
        "DW-••90": 45_000,
    }
    assert {f["account_id"] for f in case["freezes"]} == {"NB-••71", "DW-••90"}


async def test_text_in_every_part_of_a_case_is_cleaned(world: World) -> None:
    """Account ids also hide in titles, reports, summaries and lists of evidence."""
    case = await world.get("BCB", f"/api/portal/cases/{world.data.theft}")
    assert "Looked up NB-••71" in [step["title"] for step in case["steps"]]
    assert "NB-••71" in case["report_to_bank"]
    assert VICTIM in case["report_to_bank"]
    assert "NB-••71 and on to DW-••90" in case["summary"]
    assert any("NB-••71" in step["evidence"] for step in case["steps"])


async def test_a_bank_reads_its_own_customers_message_in_full(world: World) -> None:
    """Nothing is hidden from the bank whose customer wrote."""
    case = await world.get("BCB", f"/api/portal/cases/{world.data.theft}")
    message = case["messages"][0]
    assert message["text"] == VICTIM_WORDS
    assert message["customer_name"] == VICTIM_NAME
    assert message["files"] == ["police-report.pdf"]
    assert message["hidden_reason"] is None
    assert case["message_to_caller"].startswith("We froze 65,000 Taka")


async def test_another_bank_is_told_why_the_message_is_hidden(world: World) -> None:
    """Also where a step quotes the message, even if it quotes only the beginning."""
    case = await world.get("NEON", f"/api/portal/cases/{world.data.theft}")
    message = case["messages"][0]
    assert message["text"] is message["customer_name"] is message["claim_summary"] is None
    assert message["files"] == []
    assert "Byte City Bank" in message["hidden_reason"]
    assert case["message_to_caller"] is None
    told = next(s for s in case["steps"] if s["title"] == "The caller answered how it happened")
    assert told["detail"] == 'The caller wrote: "[the customer\'s words are hidden]..."'


async def test_names_a_model_wrote_into_a_step_are_replaced(world: World) -> None:
    """A model's summary can say who filed a police report. We don't rely on its prompt."""
    path = f"cases/{world.data.theft}"

    async def read(who: str, area: str) -> tuple[str, str]:
        """Title and detail of the step that sums up the caller's file."""
        case = await world.get(who, f"/api/{area}/{path}")
        step = next(s for s in case["steps"] if s["title"].startswith("Read the caller's file"))
        return step["title"], step["detail"]

    title = "Read the caller's file: the customer_report.pdf"
    hidden = "the customer filed a police report together with the customer. It says that "
    assert await read("admin", "admin") == (title, f"{hidden}the customer received the money.")
    # Neon Bank knows its own customer, and only that one.
    assert await read("NEON", "portal") == (title, f"{hidden}KARIM PLACEHOLDER received the money.")
    own = "Salma filed a police report together with Rahim Pretend. It says that "
    assert await read("BCB", "portal") == (
        "Read the caller's file: salma_sample_report.pdf",
        f"{own}the customer received the money.",
    )


async def test_details_of_an_account_stay_with_its_bank(world: World) -> None:
    """The other bank sees the judgement and the kind of signs, not what the customer did."""

    def suspect(case: dict[str, Any]) -> dict[str, Any]:
        """The suspected account, whose last two digits everybody sees."""
        return next(a for a in case["accounts"] if a["account_id"].endswith("71"))

    path = f"/api/portal/cases/{world.data.theft}"
    for_bcb = suspect(await world.get("BCB", path))
    for_neon = suspect(await world.get("NEON", path))
    shared = ("band", "score", "role", "stolen_resting")
    assert [for_bcb[key] for key in shared] == [for_neon[key] for key in shared]
    assert [(r["code"], r["points"]) for r in for_bcb["reasons"]] == [
        (r["code"], r["points"]) for r in for_neon["reasons"]
    ]
    assert {r["text"] for r in for_bcb["reasons"]} == {
        "Only Neon Bank sees the details of its own account."
    }
    assert for_neon["reasons"][0]["text"] == "Sent 60,000 Taka on to DW-••90 in 4 min."


async def test_a_linked_case_of_strangers_is_counted_but_not_described(world: World) -> None:
    """It helps to know that the account appeared before, but not in whose case."""
    path = f"/api/portal/cases/{world.data.theft}"
    for link in (await world.get("BCB", path))["links"]:
        assert link == {
            "case_id": None,
            "title": "A case that does not concern your bank",
            "account_id": "NB-••71",
            "visible": False,
        }
    links = (await world.get("NEON", path))["links"]
    assert {link["case_id"] for link in links} == {
        str(world.data.second_theft),
        str(world.data.refused),
    }
    assert any("OH-••21" in link["title"] for link in links)


async def test_a_used_correction_is_shown_without_its_hidden_case(world: World) -> None:
    """The reason matters to the reader; the case it came from may be another bank's."""
    path = f"cases/{world.data.unsure}"
    used = (await world.get("BCB", f"/api/portal/{path}"))["corrections_used"]
    assert used[0]["reason"] == "A busy evening alone is not fraud for a shop."
    assert used[0]["from_case"] is None
    for_admin = (await world.get("admin", f"/api/admin/{path}"))["corrections_used"]
    assert for_admin[0]["from_case"] == str(world.data.wrong_freeze)


async def test_the_note_explains_what_the_reader_sees(world: World) -> None:
    """Each reader gets the reason that is true for them."""
    path = f"cases/{world.data.theft}"
    bcb = (await world.get("BCB", f"/api/portal/{path}"))["visibility_note"]
    neon = (await world.get("NEON", f"/api/portal/{path}"))["visibility_note"]
    admin = (await world.get("admin", f"/api/admin/{path}"))["visibility_note"]
    assert "your customer wrote" in bcb
    assert "Doel Wallet and Neon Bank" in bcb
    assert "stolen money reached an account at your bank" in neon
    assert "you run the service" in admin


async def test_city_times_keep_the_citys_offset(world: World) -> None:
    """An officer should see the hour the customer saw on their phone."""
    case = await world.get("BCB", f"/api/portal/cases/{world.data.theft}")
    assert case["opened_at"] == "2027-01-01T22:55:00+06:00"
    assert all(step["city_at"].endswith("+06:00") for step in case["steps"])
