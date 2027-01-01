"""The officer's and the admin's daily work: lists, search, documents, notices, cost."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import func, select

from app.infrastructure.db.tables import (
    AuditEntry,
    BankDocument,
    Case,
    Correction,
    LlmCall,
    Notice,
    OutboxAction,
    Run,
)
from tests.integration.test_portal_world import World, fresh_world, running_portal
from tests.support.sample_data import SHOP, UNCLEAR_ACCOUNT, VICTIM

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


# --- Lists ------------


async def test_pages_show_every_case_once_and_newest_first(world: World) -> None:
    """Follow `next` to the end and nothing is missing or repeated."""
    seen: list[str] = []
    path = "/api/portal/cases?limit=10"
    async with world.browser("BCB") as browser:
        page = (await browser.get(path)).json()
        seen += [row["id"] for row in page["items"]]
        while page["next"]:
            page = (await browser.get(path, params={"cursor": page["next"], "limit": 10})).json()
            seen += [row["id"] for row in page["items"]]
    newest_first = [world.data.unsure, world.data.theft, *world.data.quiet]
    assert seen == [str(case) for case in newest_first]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("status=OPEN", ["unsure"]),
        ("attention=urgent", ["unsure"]),
        ("attention=unsure", ["unsure", "theft"]),
        ("outcome=PARTIAL", ["theft"]),
        ("status=&attention=&outcome=&q=phone", ["unsure"]),
        ("q=K-4", ["unsure"]),
        ("q=TX-9000002", ["theft"]),
        (f"q={VICTIM}", ["theft"]),
        ("q=%25", []),
    ],
)
async def test_cases_can_be_filtered(world: World, query: str, expected: list[str]) -> None:
    """Empty filters count as none, and % is an ordinary character instead of a wildcard."""
    page = await world.get("BCB", f"/api/portal/cases?{query}")
    assert [row["id"] for row in page["items"]] == [str(getattr(world.data, e)) for e in expected]


async def test_the_first_page_counts_what_its_lists_show(world: World) -> None:
    """Numbers that don't match the list behind them would cost the officer's trust."""
    overview = await world.get("BCB", "/api/portal/overview")
    for number, query in (
        ("open_cases", "status=OPEN"),
        ("urgent_cases", "attention=urgent"),
        ("unsure_cases", "attention=unsure"),
    ):
        page = await world.get("BCB", f"/api/portal/cases?{query}")
        assert overview[number] == len(page["items"])
    assert len(overview["recent"]) == 6
    neon = await world.get("NEON", "/api/portal/overview")
    assert (neon["frozen_amount"], neon["active_freezes"]) == (20_000, 1)


async def test_freezes_name_the_document_that_allowed_them(world: World) -> None:
    """A released freeze stays in the list, and can be filtered out."""
    freezes = (await world.get("NEON", "/api/portal/freezes"))["items"]
    assert {f["status"] for f in freezes} == {"ACTIVE", "RELEASED"}
    active = (await world.get("NEON", "/api/portal/freezes?status=ACTIVE"))["items"]
    assert [(f["basis"], f["basis_title"]) for f in active] == [
        ("NB-C92", "Sample Circular: short freezes")
    ]


async def test_search_covers_every_kind_of_record(world: World) -> None:
    """One word can be in a case, a message, a document and a notice."""
    bcb = "/api/portal/search?q="
    hours = await world.get("BCB", f"{bcb}Thursday")
    assert hours["messages"][0]["case_id"] is None  # a question, never a case
    assert [n["title"] for n in hours["notices"]] == ["Thursday hours (sample)"]
    accounts = (await world.get("BCB", f"{bcb}{VICTIM}"))["accounts"]
    assert accounts == [{"account_id": VICTIM, "bank": "BCB", "cases": 1}]
    documents = (await world.get("BCB", f"{bcb}100%25"))["documents"]
    assert [d["document_id"] for d in documents] == ["BC-N94"]
    empty = await world.get("BCB", bcb)
    assert all(found == [] for found in empty.values())


# --- Documents ------------


async def test_every_document_says_whether_it_counts(world: World) -> None:
    """Old, future, withdrawn and powerless documents stay readable, with the reason."""

    def status(answer: dict[str, Any]) -> dict[str, tuple[bool, str]]:
        """Document id -> (in force, first words of the note)."""
        return {
            d["document_id"]: (d["in_force"], " ".join(d["note"].split()[:3]))
            for d in answer["items"]
        }

    bcb = status(await world.get("BCB", "/api/portal/documents"))
    neon = status(await world.get("NEON", "/api/portal/documents"))
    assert bcb["BC-M91"] == (False, "Replaced by BC-M92")
    assert bcb["BC-M92"] == (True, "In force since")
    assert bcb["BC-C93"] == (False, "Takes effect on")
    assert bcb["CN-90"] == (True, "In force since")
    assert bcb["XX-01"] == (False, "Sample Vigilance Council")
    assert neon["NB-C92"] == (False, "The bank withdrew")
    assert neon["NB-C95"] == (True, "In force since")


async def test_a_powerless_document_names_the_city_rule(world: World) -> None:
    """An officer must not take an official-looking paper for a rule."""
    document = await world.get("BCB", "/api/portal/documents/XX-01")
    assert document["in_force"] is False
    assert "City Notice 1" in document["note"]
    assert document["body"].startswith("# Sample Directive")


# --- Notices ------------


async def test_a_case_shows_the_rule_of_its_own_night(world: World) -> None:
    """Two nights bring different changes under one number. A case keeps the one it used."""
    async with world.db.transaction() as session:
        case = await session.get_one(Case, world.data.theft)
        old = await session.get_one(Run, case.run_id)
        later = Run(
            city_url=old.city_url,
            city_run_id="R-LATER",
            status="RUNNING",
            created_at=old.created_at + timedelta(days=1),
        )
        session.add(later)
        await session.flush()
        for run, text in ((old, "up to 5,000 Tk"), (later, "up to 9,000 Tk")):
            session.add(
                BankDocument(
                    run_id=run.id, document_id="BC-CHANGE", issuer="BCB", title="A change",
                    issued=date(2026, 12, 31), effective=date(2026, 12, 31),
                    format="TEXT", body=text,
                    content_hash=text,
                )
            )  # fmt: skip
    path = "/api/portal/documents/BC-CHANGE"
    assert (await world.get("BCB", path))["body"] == "up to 9,000 Tk"
    for_case = await world.get("BCB", f"{path}?case={world.data.theft}")
    assert for_case["body"] == "up to 5,000 Tk"
    assert "earlier night" in for_case["note"]


async def test_all_cases_of_one_run_can_be_found(world: World) -> None:
    """Every run starts again at K-1, so officers search for the run."""
    row = (await world.get("BCB", "/api/portal/cases?limit=1"))["items"][0]
    found = (await world.get("BCB", f"/api/portal/cases?q={row['run'].lower()}"))["items"]
    assert row["id"] in [hit["id"] for hit in found]
    assert (await world.get("BCB", f"/api/portal/cases?q={row['run']}9"))["items"] == []


async def test_a_refusal_by_a_bank_is_shown_until_a_later_request_is_accepted(
    world: World,
) -> None:
    """Technically the request worked, so it is no failure. An operator must see it anyway."""
    async with world.db.transaction() as session:
        case = await session.get_one(Case, world.data.theft)
        for minute, result in enumerate(
            ({"status": "REJECTED", "reason": "BASIS_INVALID"}, {"status": "ACCEPTED"})
        ):
            session.add(
                OutboxAction(
                    run_id=case.run_id, case_id=case.id, type="CONFIRM_FREEZE", params={},
                    idempotency_key=f"refusal-{minute}", status="DONE", result=result,
                    created_at=datetime.now(UTC) + timedelta(minutes=minute),
                )
            )  # fmt: skip
    failures = (await world.get("admin", "/api/admin/failures"))["items"]
    refusal = next(f for f in failures if f["where"] == "REFUSAL")
    assert (refusal["what"], refusal["resolved"]) == ("CONFIRM_FREEZE: BASIS_INVALID", True)


async def test_a_notice_can_be_written_changed_and_removed(world: World) -> None:
    """Removing hides the notice everywhere but keeps the row, for answers that used it."""
    async with world.browser("BCB") as browser:
        written = await browser.post(
            "/api/portal/notices", json={"title": " Eid hours ", "body": "Closed on Monday."}
        )
        assert written.status_code == 201
        notice = written.json()
        assert (notice["title"], notice["by"]) == ("Eid hours", "Officer BCB")
        path = f"/api/portal/notices/{notice['id']}"

        changed = await browser.put(path, json={"title": "Eid hours", "body": "Closed on Tuesday."})
        assert changed.json()["body"] == "Closed on Tuesday."
        listed = (await browser.get("/api/portal/notices")).json()["items"]
        assert listed[0]["body"] == "Closed on Tuesday."

        assert (await browser.delete(path)).status_code == 204
        assert (await browser.delete(path)).status_code == 404
        listed = (await browser.get("/api/portal/notices")).json()["items"]
        assert notice["id"] not in [n["id"] for n in listed]

    async with world.db.transaction() as session:
        kept = await session.scalar(select(func.count()).where(Notice.title == "Eid hours"))
        actions = list(await session.scalars(select(AuditEntry.action).order_by(AuditEntry.id)))
    assert kept == 1
    assert actions == ["NOTICE_ADDED", "NOTICE_CHANGED", "NOTICE_REMOVED"]


async def test_a_notice_has_limits(world: World) -> None:
    """A notice is a short message: not empty, and not a whole document."""
    async with world.browser("BCB") as browser:
        for title, body in (("", "x"), ("  ", "x"), ("x", ""), ("x" * 121, "x"), ("x", "x" * 2001)):
            answer = await browser.post("/api/portal/notices", json={"title": title, "body": body})
            assert (answer.status_code, answer.json()["error"]) == (422, "INVALID_INPUT")


# --- Corrections ------------


async def test_a_correction_keeps_the_signs_of_the_wrong_decision(world: World) -> None:
    """The signs are how a later, similar case finds it. A phone number is never kept."""
    path = f"/api/portal/cases/{world.data.unsure}"
    form = {
        "account_id": UNCLEAR_ACCOUNT,
        "verdict": "SHOULD_NOT_FREEZE",
        "reason": "Known seller, I called 01700-123456 to check.",
    }
    async with world.browser("BCB") as browser:
        answer = await browser.post(f"{path}/corrections", json=form)
        shown = (await browser.get(path)).json()["corrections"]
    assert answer.status_code == 201
    assert answer.json()["by"] == "Officer BCB"
    assert shown == [answer.json()]
    assert "123456" not in answer.text

    async with world.db.transaction() as session:
        stored = await session.scalar(select(Correction).where(Correction.bank == "BCB"))
    assert stored.signals == ["MANY_STRANGERS", "OFFICER_CORRECTION"]


async def test_another_bank_sees_a_correction_without_its_author(world: World) -> None:
    """Colleagues at other banks learn what was said, not who said it."""
    path = f"/api/portal/cases/{world.data.theft}"
    form = {"account_id": SHOP, "verdict": "SHOULD_NOT_FREEZE", "reason": f"{SHOP} is honest."}
    async with world.browser("NEON") as browser:
        assert (await browser.post(f"{path}/corrections", json=form)).status_code == 201
    seen = (await world.get("BCB", path))["corrections"][0]
    assert seen["account_id"] == "NB-••55"
    assert seen["reason"] == "NB-••55 is honest."
    assert seen["by"] == "An officer at Neon Bank"


# --- Cost, activity, failures ------------


async def test_the_cost_of_a_case_is_one_number_everywhere(world: World) -> None:
    """The list, the page of the case and the admin's cost page show the same sum."""
    async with world.db.transaction() as session:
        total = await session.scalar(
            select(func.sum(LlmCall.cost_usd)).where(LlmCall.case_id == world.data.theft)
        )
    assert total == Decimal("0.00062000")
    case_id = str(world.data.theft)
    row = next(
        r for r in (await world.get("BCB", "/api/portal/cases"))["items"] if r["id"] == case_id
    )
    detail = await world.get("BCB", f"/api/portal/cases/{case_id}")
    costs = await world.get("admin", "/api/admin/costs")
    by_case = {c["case_id"]: c["cost_usd"] for c in costs["by_case"]}
    numbers = [row["llm_cost_usd"], detail["llm_cost_usd"], detail["llm"]["cost_usd"]]
    assert numbers == [by_case[case_id]] * 3 == [pytest.approx(0.00062)] * 3
    assert len(detail["llm"]["calls"]) == 3


async def test_all_costs_add_up_to_the_total(world: World) -> None:
    """By model, by purpose, and by case plus what belongs to no case."""
    costs = await world.get("admin", "/api/admin/costs")
    total = pytest.approx(costs["total_usd"])
    assert sum(m["cost_usd"] for m in costs["by_model"]) == total
    assert sum(p["cost_usd"] for p in costs["by_purpose"]) == total
    assert sum(c["cost_usd"] for c in costs["by_case"]) + costs["shared_usd"] == total
    assert sum(m["calls"] for m in costs["by_model"]) == costs["calls"]
    assert costs["shared_usd"] == pytest.approx(0.000497)


async def test_failures_say_whether_they_are_settled(world: World) -> None:
    """Something that worked on the second try is worth knowing, but needs no help."""
    failures = (await world.get("admin", "/api/admin/failures"))["items"]
    found = {(f["where"], f["what"].split(":")[0], f["resolved"]) for f in failures}
    assert found == {
        ("EVENT", "MESSAGE (event 3)", True),
        ("EVENT", "RULE_CHANGED (event 4)", False),
        ("ACTION", "REQUEST_FREEZE", True),
        ("ACTION", "ASK_CALLER", False),
        ("MODEL_CALL", "JUDGE_STORY with sample-model-small", False),
    }


async def test_activity_can_be_limited_to_one_bank(world: World) -> None:
    """Newest first, page by page, and only steps that concern the chosen bank."""
    path = "/api/admin/activity"
    async with world.browser("admin") as browser:
        first = (await browser.get(path, params={"limit": 5})).json()
        second = (await browser.get(path, params={"limit": 5, "cursor": first["next"]})).json()
        neon = (await browser.get(path, params={"bank": "NEON", "limit": 100})).json()
    assert len(first["items"]) == len(second["items"]) == 5
    assert {row["bank"] for row in neon["items"]} == {"NEON", None}
    assert str(world.data.unsure) not in {row["case_id"] for row in neon["items"]}


async def test_the_admin_overview_counts_all_banks(world: World) -> None:
    """Banks without a portal are counted too: their cases are handled all the same."""
    overview = await world.get("admin", "/api/admin/overview")
    assert [run["run"] for run in overview["runs"]] == ["R-2", "R-1"]
    assert overview["totals"]["cases"] == 29
    assert overview["totals"]["frozen_amount"] == 65_000
    banks = {bank["bank"]: bank for bank in overview["by_bank"]}
    assert (banks["NEON"]["cases"], banks["NEON"]["frozen_amount"]) == (4, 20_000)
    assert (banks["OHB"]["status"], banks["OHB"]["cases"]) == ("PENDING", 1)
