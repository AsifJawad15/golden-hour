"""What a request needs before its handler runs: who is asking, and may they.

The signed-in person is read from the database on every request, together with the status
of their bank. That costs one indexed query and buys something a token can't give: when
the admin suspends an officer or a bank, their very next request is refused.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Request
from sqlalchemy import select

from app.api.errors import ApiError
from app.api.throttle import LoginThrottle
from app.api.visibility import Viewer, portal_access
from app.config import Settings
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import BankTenant, User, UserSession

SESSION_COOKIE = "gh_session"
_READING = frozenset({"GET", "HEAD", "OPTIONS"})
_THIS_COMPUTER = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True, slots=True)
class SignedIn:
    """The person behind a request, as the database knows them right now."""

    user_id: uuid.UUID
    email: str
    name: str
    role: str
    bank: str | None
    bank_name: str | None
    access: str

    @property
    def viewer(self) -> Viewer:
        """What the visibility rules need to know about this person, and nothing more."""
        return Viewer(bank=self.bank, is_admin=self.role == "ADMIN")


# --- Shared parts of the app --------------------------------------------------------------


def get_db(request: Request) -> Database:
    """The database the app was started with."""
    return request.app.state.db


def get_settings(request: Request) -> Settings:
    """The settings the app was started with."""
    return request.app.state.settings


def get_throttle(request: Request) -> LoginThrottle:
    """One per running app, created with the first sign-in."""
    state = request.app.state
    if not hasattr(state, "login_throttle"):
        state.login_throttle = LoginThrottle()
    return state.login_throttle


Db = Annotated[Database, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]
Throttle = Annotated[LoginThrottle, Depends(get_throttle)]


# --- Who is asking ------------------------------------------------------------------------


def session_hash(token: str) -> str:
    """Only this is stored. Someone who reads the database still can't sign in with it."""
    return hashlib.sha256(token.encode()).hexdigest()


async def signed_in(request: Request, db: Db) -> SignedIn:
    """Find the person behind the session cookie, or answer 401."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise signed_out()
    async with db.transaction() as session:
        row = (
            await session.execute(
                select(User, BankTenant)
                .join(UserSession, UserSession.user_id == User.id)
                .outerjoin(BankTenant, BankTenant.bank == User.bank)
                .where(
                    UserSession.token_hash == session_hash(token),
                    UserSession.expires_at > datetime.now(UTC),
                )
            )
        ).first()
    if row is None:
        raise signed_out()
    return describe(*row)


def describe(user: User, tenant: BankTenant | None) -> SignedIn:
    """Combine a user and their bank into the person a request works with."""
    return SignedIn(
        user_id=user.id,
        email=user.email,
        name=user.name,
        role=user.role,
        bank=user.bank,
        bank_name=tenant.name if tenant else None,
        access=portal_access(user.role, user.status, tenant.status if tenant else None),
    )


def signed_out() -> ApiError:
    """The answer for a missing, unknown or expired session. It doesn't say which."""
    return ApiError(401, "SIGNED_OUT", "Please sign in.")


async def with_access(user: Annotated[SignedIn, Depends(signed_in)]) -> SignedIn:
    """Let only approved people through, and tell the others what they wait for."""
    if user.access == "PENDING":
        raise ApiError(403, "ACCESS_PENDING", "Your access is waiting for approval.")
    if user.access != "ACTIVE":
        raise ApiError(403, "ACCESS_SUSPENDED", "Your access is suspended.")
    return user


async def officer(user: Annotated[SignedIn, Depends(with_access)]) -> SignedIn:
    """Let only officers of a bank through."""
    if user.role != "OFFICER" or not user.bank:
        raise ApiError(403, "FORBIDDEN", "This page is for bank officers.")
    return user


async def admin(user: Annotated[SignedIn, Depends(with_access)]) -> SignedIn:
    """Let only our own staff through."""
    if user.role != "ADMIN":
        raise ApiError(403, "FORBIDDEN", "This page is for the service's own staff.")
    return user


Anyone = Annotated[SignedIn, Depends(signed_in)]
Officer = Annotated[SignedIn, Depends(officer)]
Admin = Annotated[SignedIn, Depends(admin)]


# --- Requests that change something -------------------------------------------------------


async def refuse_foreign_writes(request: Request) -> None:
    """Stop another website from acting with an officer's cookie (CSRF).

    The cookie is SameSite=Lax already. On top of it, every change must say that it is
    JSON, which a form on another site can't do, and must not come from another origin.
    """
    if request.method in _READING:
        return
    origin = request.headers.get("origin")
    told_foreign = request.headers.get("sec-fetch-site") == "cross-site"  # said by the browser
    if told_foreign or (
        origin is not None and not _same_site(origin, request.headers.get("host", ""))
    ):
        raise ApiError(403, "FOREIGN_ORIGIN", "This request came from another website.")
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/json":
        raise ApiError(415, "JSON_ONLY", "Send this request as application/json.")


def _same_site(origin: str, host: str) -> bool:
    """Compares host and port. The scheme may differ because HTTPS ends at the proxy.

    While developing, the front end runs on another port of the same computer. That is
    allowed only if both sides are this computer, so never on a real host name.
    """
    try:
        sender, receiver = urlsplit(origin), urlsplit(f"//{host}")
    except ValueError:
        return False
    if sender.hostname in _THIS_COMPUTER and receiver.hostname in _THIS_COMPUTER:
        return True
    return bool(sender.netloc) and sender.netloc.lower() == host.lower()
