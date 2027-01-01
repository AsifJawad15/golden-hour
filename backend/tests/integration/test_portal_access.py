"""Who can reach what: every kind of visitor against every address of the portal API."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import select

from app.infrastructure.db.tables import AuditEntry, Case, FreezeRecord, Notice, OutboxAction
from tests.integration.test_portal_world import World, fresh_world, running_portal
from tests.support.sample_data import SECOND_SUSPECT, SUSPECT, UNCLEAR_ACCOUNT

NOTICE = {"title": "Friday hours", "body": "We open at 9 AM on Friday."}
CORRECTION = {"verdict": "SHOULD_NOT_FREEZE", "reason": "This seller is known to us."}

# (method, path, body). {names} are filled in from the sample data.
OFFICER_REQUESTS = [
    ("GET", "/api/portal/overview", None),
    ("GET", "/api/portal/cases", None),
    ("GET", "/api/portal/cases/{case_id}", None),
    ("POST", "/api/portal/cases/{case_id}/corrections", CORRECTION),
    ("GET", "/api/portal/freezes", None),
    ("GET", "/api/portal/documents", None),
    ("GET", "/api/portal/documents/{document_id}", None),
    ("GET", "/api/portal/notices", None),
    ("POST", "/api/portal/notices", NOTICE),
    ("PUT", "/api/portal/notices/{notice_id}", NOTICE),
    ("DELETE", "/api/portal/notices/{notice_id}", None),
    ("GET", "/api/portal/search", None),
]
ADMIN_REQUESTS = [
    ("GET", "/api/admin/overview", None),
    ("GET", "/api/admin/banks", None),
    ("POST", "/api/admin/banks/{bank}/approve", None),
    ("POST", "/api/admin/banks/{bank}/suspend", None),
    ("POST", "/api/admin/users/{user_id}/approve", None),
    ("POST", "/api/admin/users/{user_id}/suspend", None),
    ("POST", "/api/admin/users/{user_id}/reset-password", None),
    ("GET", "/api/admin/activity", None),
    ("GET", "/api/admin/failures", None),
    ("GET", "/api/admin/health", None),
    ("GET", "/api/admin/costs", None),
    ("GET", "/api/admin/cases", None),
    ("GET", "/api/admin/cases/{case_id}", None),
    ("GET", "/api/admin/search", None),
]
OPEN_TO_ALL = {"/api/auth/signup", "/api/auth/login", "/api/auth/logout", "/api/auth/me"}
FOR_ONESELF = {"/api/auth/password"}  # whoever is signed in, for their own account only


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


async def send(browser: AsyncClient, world: World, request: tuple[str, str, Any]) -> Response:
    """Send one request of the lists above, with real ids from the sample data."""
    method, path, body = request
    address = path.format(
        case_id=world.data.theft,
        document_id="BC-M92",
        notice_id=world.data.notices["BCB"],
        bank="OHB",
        user_id=world.data.waiting_officers["OHB"],
    )
    return await browser.request(method, address, json=body)


async def test_this_matrix_covers_every_address(world: World) -> None:
    """A new endpoint fails here until somebody decides who may use it."""
    listed = {(method, path) for method, path, _ in OFFICER_REQUESTS + ADMIN_REQUESTS}
    existing = {
        (method.upper(), path)
        for path, methods in world.app.openapi()["paths"].items()
        for method in methods
        if path.startswith("/api/") and path not in OPEN_TO_ALL | FOR_ONESELF
    }
    assert existing == listed


async def test_only_somebody_signed_in_can_change_a_password(world: World) -> None:
    async with world.browser() as browser:
        form = {"current": "whatever it was", "new": "whatever it will be"}
        assert (await browser.post("/api/auth/password", json=form)).status_code == 401


@pytest.mark.parametrize(
    ("who", "status", "error"),
    [
        (None, 401, "SIGNED_OUT"),
        ("waiting", 403, "ACCESS_PENDING"),
        ("bank waiting", 403, "ACCESS_PENDING"),
        ("suspended", 403, "ACCESS_SUSPENDED"),
    ],
)
async def test_without_access_everything_is_closed(
    world: World, who: str | None, status: int, error: str
) -> None:
    """Strangers, people waiting for approval and suspended people get nothing at all."""
    async with world.browser(who) as browser:
        for request in OFFICER_REQUESTS + ADMIN_REQUESTS:
            answer = await send(browser, world, request)
            assert (answer.status_code, answer.json()["error"]) == (status, error), request


async def test_an_officer_reaches_the_portal_but_not_the_admin_panel(world: World) -> None:
    """Being approved for a bank gives no right over the service itself."""
    async with world.browser("BCB") as browser:
        for request in OFFICER_REQUESTS:
            assert (await send(browser, world, request)).is_success, request
        for request in ADMIN_REQUESTS:
            answer = await send(browser, world, request)
            assert (answer.status_code, answer.json()["error"]) == (403, "FORBIDDEN"), request


async def test_the_admin_reaches_the_panel_but_acts_for_no_bank(world: World) -> None:
    """The admin belongs to no bank, so the portal has nothing to show or to change."""
    async with world.browser("admin") as browser:
        for request in ADMIN_REQUESTS:
            assert (await send(browser, world, request)).is_success, request
        for request in OFFICER_REQUESTS:
            answer = await send(browser, world, request)
            assert (answer.status_code, answer.json()["error"]) == (403, "FORBIDDEN"), request


# --- One bank against another -------------------------------------------------------------


async def test_a_foreign_case_looks_exactly_like_a_missing_one(world: World) -> None:
    """A different answer would tell an officer that the case exists."""
    async with world.browser("NEON") as browser:
        for case_id in (world.data.unsure, world.data.quiet[0]):
            foreign = await browser.get(f"/api/portal/cases/{case_id}")
            missing = await browser.get(f"/api/portal/cases/{uuid.uuid4()}")
            assert foreign.status_code == missing.status_code == 404
            assert foreign.json() == missing.json()
            correction = await browser.post(
                f"/api/portal/cases/{case_id}/corrections", json=CORRECTION
            )
            assert correction.status_code == 404


async def test_lists_only_contain_what_concerns_the_bank(world: World) -> None:
    """Each bank gets its own cases, its own freezes, and documents it can use."""
    data = world.data
    theirs = {
        "BCB": {data.theft, data.unsure, *data.quiet},
        "NEON": {data.theft, data.second_theft, data.refused, data.wrong_freeze},
        "DOEL": {data.theft, data.unsure},
    }
    for bank, expected in theirs.items():
        cases = await world.get(bank, "/api/portal/cases?limit=100")
        assert {row["id"] for row in cases["items"]} == {str(case) for case in expected}
        freezes = await world.get(bank, "/api/portal/freezes")
        assert {row["bank"] for row in freezes["items"]} <= {bank}
        documents = await world.get(bank, "/api/portal/documents")
        issuers = {row["issuer"] for row in documents["items"]}
        assert issuers <= {bank, "CITY", "Sample Vigilance Council"}


async def test_another_banks_documents_and_notices_are_out_of_reach(world: World) -> None:
    """Knowing the id of a notice is not enough to change it."""
    foreign_notice = f"/api/portal/notices/{world.data.notices['NEON']}"
    async with world.browser("BCB") as browser:
        answers = [
            await browser.get("/api/portal/documents/NB-M91"),
            await browser.put(foreign_notice, json=NOTICE),
            await browser.delete(foreign_notice),
        ]
    assert [answer.status_code for answer in answers] == [404, 404, 404]
    async with world.db.transaction() as session:
        notice = await session.get_one(Notice, world.data.notices["NEON"])
    assert notice.title == "App maintenance (sample)"
    assert notice.removed_at is None


async def test_an_officer_can_only_judge_accounts_of_their_own_bank(world: World) -> None:
    """The refusal is the same for a right and a wrong guess, so it gives no hint."""
    path = f"/api/portal/cases/{world.data.unsure}/corrections"
    async with world.browser("BCB") as browser:
        own = await browser.post(path, json=CORRECTION | {"account_id": UNCLEAR_ACCOUNT})
        in_the_case = await browser.post(path, json=CORRECTION | {"account_id": "DW-9012"})
        elsewhere = await browser.post(path, json=CORRECTION | {"account_id": "DW-9999"})
    assert own.status_code == 201
    assert in_the_case.status_code == elsewhere.status_code == 422
    assert in_the_case.json() == elsewhere.json()


async def test_search_does_not_confirm_a_guess_about_another_bank(world: World) -> None:
    """These texts are in cases BCB may open, but hidden there. Finding them would leak them."""
    async with world.browser("BCB") as browser:
        for guess in (SUSPECT, SECOND_SUSPECT, SUSPECT[3:], "Karim", "Jamal Fictional"):
            found = (await browser.get("/api/portal/search", params={"q": guess})).json()
            assert found["accounts"] == found["cases"] == [], guess
            listed = (await browser.get("/api/portal/cases", params={"q": guess})).json()
            assert listed["items"] == [], guess


# --- Approval and suspension ----------------------------------------------------------------


async def test_suspending_an_officer_works_on_their_next_request(world: World) -> None:
    """They stay signed in, but the same cookie opens nothing any more."""
    async with world.browser("BCB") as officer, world.browser("admin") as admin:
        assert (await officer.get("/api/portal/overview")).status_code == 200
        user = f"/api/admin/users/{world.users['BCB']}"

        assert (await admin.post(f"{user}/suspend")).json()["status"] == "SUSPENDED"
        refused = await officer.get("/api/portal/overview")
        assert refused.json()["error"] == "ACCESS_SUSPENDED"
        assert (await officer.get("/api/auth/me")).json()["access"] == "SUSPENDED"

        assert (await admin.post(f"{user}/approve")).json()["status"] == "APPROVED"
        assert (await officer.get("/api/portal/overview")).status_code == 200


async def test_suspending_a_bank_closes_its_portal_and_nothing_else(world: World) -> None:
    """Cases, freezes and waiting actions stay as they are: the customers must not suffer."""

    async def records() -> list[list[Any]]:
        """Everything that matters about the work on cases."""
        async with world.db.transaction() as session:
            return [
                sorted((await session.execute(select(*columns))).all(), key=str)
                for columns in (
                    (Case.id, Case.status, Case.outcome),
                    (FreezeRecord.freeze_id, FreezeRecord.status),
                    (OutboxAction.id, OutboxAction.status),
                )
            ]

    before = await records()
    async with (
        world.browser("BCB") as bcb,
        world.browser("NEON") as neon,
        world.browser("admin") as admin,
    ):
        answer = await admin.post("/api/admin/banks/BCB/suspend")
        assert answer.json()["status"] == "SUSPENDED"
        assert (await bcb.get("/api/portal/cases")).json()["error"] == "ACCESS_SUSPENDED"
        assert (await neon.get("/api/portal/cases")).status_code == 200
        await admin.post("/api/admin/banks/BCB/approve")
        assert (await bcb.get("/api/portal/cases")).status_code == 200
    assert await records() == before


async def test_approving_a_bank_lets_in_those_who_wait_at_that_moment(world: World) -> None:
    """Otherwise the admin would have to approve a new bank twice."""
    async with world.browser("admin") as admin:
        bank = (await admin.post("/api/admin/banks/OHB/approve")).json()
    assert bank["status"] == "APPROVED"
    assert [officer["status"] for officer in bank["officers"]] == ["APPROVED"]


async def test_a_second_approval_does_not_let_in_a_newcomer(world: World) -> None:
    """BCB is approved already, and one of its officers signed up later."""
    async with world.browser("admin") as admin, world.browser("waiting") as newcomer:
        await admin.post("/api/admin/banks/BCB/approve")
        assert (await newcomer.get("/api/portal/cases")).json()["error"] == "ACCESS_PENDING"
        await admin.post(f"/api/admin/users/{world.users['waiting']}/approve")
        assert (await newcomer.get("/api/portal/cases")).status_code == 200


async def test_an_admin_can_not_be_suspended_from_the_panel(world: World) -> None:
    """One wrong click must not lock everybody out of the admin panel."""
    async with world.browser("admin") as admin:
        answer = await admin.post(f"/api/admin/users/{world.users['admin']}/suspend")
        assert answer.status_code == 404
        assert (await admin.get("/api/admin/banks")).status_code == 200


async def test_decisions_of_the_admin_are_on_record(world: World) -> None:
    """Approving and suspending leave a line in the audit list."""
    async with world.browser("admin") as admin:
        await admin.post("/api/admin/banks/OHB/approve")
        await admin.post(f"/api/admin/users/{world.users['BCB']}/suspend")
    async with world.db.transaction() as session:
        actions = set(await session.scalars(select(AuditEntry.action)))
    assert {"BANK_APPROVED", "OFFICER_SUSPENDED"} <= actions


async def test_opening_a_suspended_bank_again_lets_in_nobody_new(world: World) -> None:
    """Somebody signed up while the bank was open or closed. An admin must look at them first."""
    async with world.browser("admin") as admin:
        await admin.post("/api/admin/banks/BCB/suspend")
        bank = (await admin.post("/api/admin/banks/BCB/approve")).json()
    status = {officer["id"]: officer["status"] for officer in bank["officers"]}
    assert bank["status"] == "APPROVED"
    assert status[str(world.users["BCB"])] == "APPROVED", "who was in before is in again"
    assert status[str(world.users["waiting"])] == "PENDING"
