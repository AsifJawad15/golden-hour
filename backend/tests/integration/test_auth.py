"""Signing up, in and out, and the protection around it."""

from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import func, select

from app.api.dependencies import SESSION_COOKIE, session_hash
from app.api.throttle import TRIES_PER_EMAIL
from app.config import Settings
from app.infrastructure.db.tables import AuditEntry, BankTenant, User, UserSession
from app.seed import seed_first_users
from tests.integration.test_portal_world import (
    PASSWORD,
    World,
    email_of,
    fresh_world,
    running_portal,
)

LOGIN = "/api/auth/login"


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


def right(who: str) -> dict[str, str]:
    """A form with the correct password."""
    return {"email": email_of(who), "password": PASSWORD}


def wrong(who: str) -> dict[str, str]:
    """A form with a password that is not correct."""
    return {"email": email_of(who), "password": "not the password"}


# --- Signing in and out ------------


async def test_signing_in_opens_the_portal(world: World) -> None:
    """The cookie is invisible to scripts, and the database only knows its hash."""
    async with world.browser() as browser:
        answer = await browser.post(LOGIN, json=right("BCB") | {"email": " BCB@People.Example "})
        assert answer.status_code == 200
        assert answer.json()["access"] == "ACTIVE"
        assert answer.json()["bank_name"] == "Byte City Bank"
        cookie = answer.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=lax" in cookie
        assert (await browser.get("/api/portal/overview")).status_code == 200
        token = browser.cookies[SESSION_COOKIE]
    async with world.db.transaction() as session:
        stored = set(await session.scalars(select(UserSession.token_hash)))
    assert token not in stored
    assert session_hash(token) in stored


async def test_the_cookie_is_only_for_https_when_the_site_is(world: World) -> None:
    """On our own computer there is no HTTPS, so this follows the settings."""
    world.app.state.settings = Settings(_env_file=None, cookie_secure=True)
    async with world.browser() as browser:
        answer = await browser.post(LOGIN, json=right("BCB"))
    assert "; secure" in answer.headers["set-cookie"].lower()


async def test_a_waiting_officer_can_sign_in_and_see_that_they_wait(world: World) -> None:
    """Otherwise they couldn't tell a missing approval from a wrong password."""
    async with world.browser() as browser:
        answer = await browser.post(LOGIN, json=right("waiting"))
        assert answer.json()["access"] == "PENDING"
        assert (await browser.get("/api/portal/cases")).json()["error"] == "ACCESS_PENDING"


async def test_unknown_email_and_wrong_password_look_the_same(world: World) -> None:
    """The answer must not tell who has an account."""
    async with world.browser() as browser:
        unknown = await browser.post(LOGIN, json=wrong("nobody"))
        known = await browser.post(LOGIN, json=wrong("BCB"))
    assert unknown.status_code == known.status_code == 401
    assert unknown.json() == known.json()
    assert unknown.json()["error"] == "BAD_LOGIN"
    async with world.db.transaction() as session:
        actors = set(
            await session.scalars(
                select(AuditEntry.actor).where(AuditEntry.action == "LOGIN_FAILED")
            )
        )
    assert actors == {"unknown email", email_of("BCB")}  # what strangers type is not kept


async def test_signing_out_ends_the_session_on_the_server(world: World) -> None:
    """A copy of the cookie is worthless afterwards."""
    async with world.browser("BCB") as browser:
        token = browser.cookies[SESSION_COOKIE]
        assert (await browser.post("/api/auth/logout")).status_code == 204
        browser.cookies.set(SESSION_COOKIE, token)
        assert (await browser.get("/api/auth/me")).json()["error"] == "SIGNED_OUT"


async def test_a_session_runs_out(world: World) -> None:
    """Checked on the server, not left to the browser."""
    async with world.browser() as browser:
        browser.cookies.set(SESSION_COOKIE, await world.start_session("BCB", timedelta(seconds=-1)))
        assert (await browser.get("/api/auth/me")).status_code == 401


# --- Signing up ------------


async def test_a_new_officer_of_an_approved_bank_still_waits(world: World) -> None:
    """Anybody can claim to work at a bank, so a person decides about each one."""
    form = {"bank": "BCB", "name": "New Person", "email": "New@bcb.example", "password": "x" * 10}
    async with world.browser() as browser:
        answer = await browser.post("/api/auth/signup", json=form)
        assert (answer.status_code, answer.json()) == (201, {"access": "PENDING"})
        signed_in = await browser.post(LOGIN, json={"email": form["email"], "password": "x" * 10})
        assert signed_in.json()["access"] == "PENDING"
        again = await browser.post("/api/auth/signup", json=form)
        assert (again.status_code, again.json()["error"]) == (409, "EMAIL_TAKEN")


async def test_the_first_officer_brings_their_bank_onto_the_waiting_list(world: World) -> None:
    """Skyline Bank had no portal until somebody asked for it."""
    form = {"bank": "SKY", "name": "First", "email": "first@sky.example", "password": "x" * 10}
    async with world.browser() as browser:
        await browser.post("/api/auth/signup", json=form)
    async with world.db.transaction() as session:
        assert (await session.get_one(BankTenant, "SKY")).status == "PENDING"


@pytest.mark.parametrize(
    "mistake",
    [
        {"bank": "CITY"},
        {"bank": "Sample Vigilance Council"},
        {"password": "x" * 9},
        {"email": "no address"},
        {"name": " "},
        {"role": "ADMIN"},
        {"status": "APPROVED"},
    ],
)
async def test_signing_up_refuses_bad_input(world: World, mistake: dict[str, str]) -> None:
    """Only the five banks, a long enough password, and nobody makes themselves admin."""
    form = {"bank": "BCB", "name": "New", "email": "new@bcb.example", "password": "x" * 10}
    async with world.browser() as browser:
        answer = await browser.post("/api/auth/signup", json=form | mistake)
    assert (answer.status_code, answer.json()["error"]) == (422, "INVALID_INPUT")


# --- Guessing and foreign websites ------------


async def test_guessing_one_password_is_stopped(world: World) -> None:
    """Even the right password has to wait then, or the limit would reveal it."""
    async with world.browser() as browser:
        for _ in range(TRIES_PER_EMAIL):
            assert (await browser.post(LOGIN, json=wrong("BCB"))).status_code == 401
        refused = await browser.post(LOGIN, json=right("BCB"))
        assert (refused.status_code, refused.json()["error"]) == (429, "TOO_MANY_TRIES")
        assert int(refused.headers["retry-after"]) > 0
        assert (await browser.post(LOGIN, json=right("NEON"))).status_code == 200


@pytest.mark.parametrize(
    ("headers", "status", "error"),
    [
        ({"Origin": "https://evil.example"}, 403, "FOREIGN_ORIGIN"),
        ({"Origin": "null"}, 403, "FOREIGN_ORIGIN"),
        ({"Origin": "http://[broken"}, 403, "FOREIGN_ORIGIN"),
        ({"Origin": "http://localhost:5173"}, 403, "FOREIGN_ORIGIN"),
        ({"Content-Type": "text/plain"}, 415, "JSON_ONLY"),
        ({"Content-Type": "application/x-www-form-urlencoded"}, 415, "JSON_ONLY"),
    ],
)
async def test_another_website_can_not_use_an_officers_cookie(
    world: World, headers: dict[str, str], status: int, error: str
) -> None:
    """Also for requests without a body, such as removing a notice."""
    path = f"/api/portal/notices/{world.data.notices['BCB']}"
    async with world.browser("BCB") as browser:
        answer = await browser.delete(path, headers=headers)
        assert (answer.status_code, answer.json()["error"]) == (status, error)
        kept = (await browser.get("/api/portal/notices")).json()["items"]
        assert len(kept) == 1


async def test_a_browser_that_says_cross_site_is_believed(world: World) -> None:
    """Some requests carry no origin, but the browser still tells where they come from."""
    async with world.browser("BCB") as browser:
        answer = await browser.post(
            "/api/portal/notices",
            json={"title": "x", "body": "y"},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
    assert (answer.status_code, answer.json()["error"]) == (403, "FOREIGN_ORIGIN")


async def test_our_own_pages_may_write(world: World) -> None:
    """Behind a proxy the page is https while we are spoken to over http."""
    path = f"/api/portal/notices/{world.data.notices['BCB']}"
    async with world.browser("BCB") as browser:
        answer = await browser.delete(path, headers={"Origin": "https://portal.test"})
    assert answer.status_code == 204


async def test_while_developing_the_front_end_may_use_another_port(world: World) -> None:
    """Allowed only when both sides are this same computer."""
    path = f"/api/portal/notices/{world.data.notices['BCB']}"
    headers = {"Origin": "http://localhost:5173", "Host": "127.0.0.1:8001"}
    async with world.browser("BCB") as browser:
        assert (await browser.delete(path, headers=headers)).status_code == 204


# --- First users ------------


def first_users(password: str) -> Settings:
    """Settings as a deployment would have them."""
    return Settings(
        _env_file=None,
        admin_email="Boss@service.example",
        admin_password=password,
        neon_email="desk@neon.example",
        neon_password=password,
    )


async def test_first_users_can_sign_in_and_seeding_can_be_repeated(world: World) -> None:
    """The service does this at every start."""
    for _ in range(2):
        await seed_first_users(world.db, first_users(PASSWORD))
    async with world.browser() as browser:
        form = {"email": "boss@service.example", "password": PASSWORD}
        assert (await browser.post(LOGIN, json=form)).json()["role"] == "ADMIN"
    async with world.db.transaction() as session:
        count = select(func.count()).where(User.email == "boss@service.example")
        assert await session.scalar(count) == 1
        no_password = select(func.count()).where(User.email.startswith("desk@bcb"))
        assert await session.scalar(no_password) == 0


async def test_a_changed_password_replaces_the_old_one(world: World) -> None:
    """Sessions that were opened with the old password end as well."""
    await seed_first_users(world.db, first_users(PASSWORD))
    form = {"email": "boss@service.example", "password": PASSWORD}
    async with world.browser() as browser:
        assert (await browser.post(LOGIN, json=form)).status_code == 200
        await seed_first_users(world.db, first_users("another password"))
        assert (await browser.get("/api/auth/me")).status_code == 401
        assert (await browser.post(LOGIN, json=form)).status_code == 401


async def test_a_restart_does_not_undo_a_suspension(world: World) -> None:
    """What the admin decided in the panel is worth more than the settings."""
    await seed_first_users(world.db, first_users(PASSWORD))
    async with world.browser("admin") as admin:
        await admin.post("/api/admin/banks/NEON/suspend")
    await seed_first_users(world.db, first_users(PASSWORD))
    async with world.db.transaction() as session:
        assert (await session.get_one(BankTenant, "NEON")).status == "SUSPENDED"


# --- A new password ------------

NEW = "a much better password"


async def test_an_officer_changes_their_password(world: World) -> None:
    """The browser in use stays signed in. Another one, perhaps a thief's, does not."""
    async with world.browser("BCB") as mine, world.browser("BCB") as other:
        answer = await mine.post("/api/auth/password", json={"current": PASSWORD, "new": NEW})
        assert answer.status_code == 204
        assert (await mine.get("/api/auth/me")).status_code == 200
        assert (await other.get("/api/auth/me")).status_code == 401
    async with world.browser() as browser:
        assert (await browser.post(LOGIN, json=right("BCB"))).status_code == 401
        assert (await browser.post(LOGIN, json=right("BCB") | {"password": NEW})).status_code == 200


@pytest.mark.parametrize(
    ("form", "status"),
    [
        ({"current": "not the password", "new": NEW}, 400),
        ({"current": PASSWORD, "new": "short"}, 422),
    ],
)
async def test_a_password_is_not_changed_by_mistake(
    world: World, form: dict[str, str], status: int
) -> None:
    async with world.browser("BCB") as browser:
        assert (await browser.post("/api/auth/password", json=form)).status_code == status
        assert (await browser.post(LOGIN, json=right("BCB"))).status_code == 200


async def test_an_open_browser_can_not_guess_the_old_password(world: World) -> None:
    async with world.browser("NEON") as browser:
        form = {"current": "not the password", "new": NEW}
        codes = [
            (await browser.post("/api/auth/password", json=form)).status_code
            for _ in range(TRIES_PER_EMAIL + 1)
        ]
    assert codes == [400] * TRIES_PER_EMAIL + [429]


async def test_an_admin_gives_an_officer_a_new_password(world: World) -> None:
    path = f"/api/admin/users/{world.users['BCB']}/reset-password"
    async with world.browser("BCB") as officer, world.browser("admin") as admin:
        assert (await officer.post(path)).status_code == 403
        given = (await admin.post(path)).json()["password"]
        assert (await officer.get("/api/auth/me")).status_code == 401
    async with world.browser() as browser:
        assert (await browser.post(LOGIN, json=right("BCB"))).status_code == 401
        fresh = right("BCB") | {"password": given}
        assert (await browser.post(LOGIN, json=fresh)).status_code == 200
    async with world.db.transaction() as session:
        entry = await session.scalar(
            select(AuditEntry).where(AuditEntry.action == "PASSWORD_RESET")
        )
    assert entry and given not in str(entry.detail)


async def test_a_password_from_the_settings_can_not_be_changed_here(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next start would bring the old one back, and everybody would be confused."""
    fixed = world.app.state.settings.model_copy(update={"bcb_email": email_of("BCB")})
    monkeypatch.setattr(world.app.state, "settings", fixed)
    async with world.browser("BCB") as officer, world.browser("admin") as admin:
        form = {"current": PASSWORD, "new": NEW}
        mine = await officer.post("/api/auth/password", json=form)
        reset = await admin.post(f"/api/admin/users/{world.users['BCB']}/reset-password")
    assert {mine.json()["error"], reset.json()["error"]} == {"FIXED_PASSWORD"}
