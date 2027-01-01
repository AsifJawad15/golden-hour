"""Sign-up, sign-in, sign-out.

Sessions live in the database instead of in a signed token (JWT). A token stays valid
until it expires; a database session ends the moment we say so, and "the admin suspends a
bank" has to work at once. The cookie holds 256 random bits, and we store only their hash.
"""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from app.api import audit
from app.api.dependencies import (
    SESSION_COOKIE,
    Anyone,
    AppSettings,
    Db,
    SignedIn,
    Throttle,
    describe,
    get_settings,
    session_hash,
)
from app.api.errors import ApiError
from app.api.passwords import hash_password, password_matches
from app.api.schemas import LogIn, Me, NewPassword, SignUp, SignUpResult
from app.config import Settings
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import BankTenant, User, UserSession

router = APIRouter(prefix="/auth", tags=["Sign-in"])


@router.post("/signup", status_code=201)
async def sign_up(form: SignUp, request: Request, db: Db, throttle: Throttle) -> SignUpResult:
    """Ask for access as an officer of one bank. An admin decides."""
    _refuse_if_too_many(throttle.try_signup(_address(request)))
    password_hash = await hash_password(form.password)
    async with db.transaction() as session:
        new_id = await session.scalar(
            insert(User)
            .values(
                email=form.email,
                name=form.name,
                password_hash=password_hash,
                role="OFFICER",
                bank=form.bank.value,
            )
            .on_conflict_do_nothing(index_elements=[User.email])
            .returning(User.id)
        )
        if new_id is None:
            # This does tell that the email is known. The limit above keeps anyone from testing
            # many, and an officer who forgot about an earlier sign-up needs to hear it.
            raise ApiError(409, "EMAIL_TAKEN", "There is already an account with this email.")
        await session.execute(
            update(BankTenant)
            .where(BankTenant.bank == form.bank.value, BankTenant.status == "NONE")
            .values(status="PENDING")
        )
        audit.record(session, form.email, "SIGN_UP", form.bank.value)
    return SignUpResult()


@router.post("/login")
async def log_in(
    form: LogIn,
    request: Request,
    response: Response,
    db: Db,
    settings: AppSettings,
    throttle: Throttle,
) -> Me:
    """Start a session. Also works while access is pending or suspended, to show that state."""
    address = _address(request)
    _refuse_if_too_many(throttle.try_login(form.email, address))
    found = await _find_user(db, form.email)
    user, tenant = found or (None, None)
    # No database connection is held here: checking a password is slow on purpose.
    if not await password_matches(form.password, user.password_hash if user else None):
        async with db.transaction() as session:
            audit.record(session, user.email if user else "unknown email", "LOGIN_FAILED", address)
        raise ApiError(401, "BAD_LOGIN", "Email or password is wrong.")
    throttle.was_right(form.email, address)

    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    lifetime = timedelta(hours=settings.session_hours)
    async with db.transaction() as session:
        old_token = request.cookies.get(SESSION_COOKIE, "")
        await session.execute(
            delete(UserSession).where(
                or_(
                    UserSession.token_hash == session_hash(old_token),
                    (UserSession.user_id == user.id) & (UserSession.expires_at <= now),
                )
            )
        )
        session.add(
            UserSession(token_hash=session_hash(token), user_id=user.id, expires_at=now + lifetime)
        )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(lifetime.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    return _me(describe(user, tenant))


@router.post("/logout", status_code=204)
async def log_out(
    request: Request, db: Db, settings: Annotated[Settings, Depends(get_settings)]
) -> Response:
    """End the session in the database too, so a copied cookie is worthless afterwards."""
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        async with db.transaction() as session:
            await session.execute(
                delete(UserSession).where(UserSession.token_hash == session_hash(token))
            )
    response = Response(status_code=204)
    response.delete_cookie(
        SESSION_COOKIE, httponly=True, samesite="lax", secure=settings.cookie_secure, path="/"
    )
    return response


@router.post("/password", status_code=204)
async def change_password(
    form: NewPassword,
    request: Request,
    user: Anyone,
    db: Db,
    settings: AppSettings,
    throttle: Throttle,
) -> Response:
    """Change one's own password. Every other browser that is signed in has to sign in again."""
    refuse_if_fixed(settings, user.email)
    address = _address(request)
    _refuse_if_too_many(throttle.try_login(user.email, address))
    found = await _find_user(db, user.email)
    old_hash = found[0].password_hash if found else None
    if not await password_matches(form.current, old_hash):
        raise ApiError(400, "WRONG_PASSWORD", "Your current password is not right.")
    throttle.was_right(user.email, address)
    new_hash = await hash_password(form.new)
    async with db.transaction() as session:
        await session.execute(
            update(User).where(User.id == user.user_id).values(password_hash=new_hash)
        )
        await session.execute(
            delete(UserSession).where(
                UserSession.user_id == user.user_id,
                UserSession.token_hash != session_hash(request.cookies[SESSION_COOKIE]),
            )
        )
        audit.record(session, user.email, "PASSWORD_CHANGED", user.email)
    return Response(status_code=204)


def refuse_if_fixed(settings: Settings, email: str) -> None:
    """The first users' passwords live in the host's settings and come back at every start."""
    if settings.owns_login(email):
        raise ApiError(
            409, "FIXED_PASSWORD", "This account's password is set in the settings of the host."
        )


@router.get("/me")
async def me(user: Anyone) -> Me:
    """Who is signed in and whether they have access. The front end asks this first."""
    return _me(user)


async def _find_user(db: Database, email: str) -> tuple[User, BankTenant | None] | None:
    """The user with this email and their bank, or None."""
    async with db.transaction() as session:
        row = (
            await session.execute(
                select(User, BankTenant)
                .outerjoin(BankTenant, BankTenant.bank == User.bank)
                .where(User.email == email)
            )
        ).first()
    return (row[0], row[1]) if row else None


def _me(user: SignedIn) -> Me:
    """The signed-in person as the front end sees them."""
    return Me(
        id=user.user_id,
        name=user.name,
        email=user.email,
        role=user.role,
        bank=user.bank,
        bank_name=user.bank_name,
        access=user.access,
    )


def _address(request: Request) -> str:
    """The client's address. Behind a proxy, uvicorn's --proxy-headers fills in the real one."""
    return request.client.host if request.client else "unknown"


def _refuse_if_too_many(wait_seconds: int) -> None:
    """Answer 429 and say how long to wait, if the throttle asked for a pause."""
    if wait_seconds:
        raise ApiError(
            429,
            "TOO_MANY_TRIES",
            f"Too many tries. Please wait {max(1, round(wait_seconds / 60))} min and try again.",
            {"Retry-After": str(wait_seconds)},
        )
