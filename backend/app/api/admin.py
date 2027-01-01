"""The admin panel: approve and suspend, watch all banks, see what failed and what it cost.

Nothing here touches a case. Suspending a bank changes one status that only the portal
reads; the workflow never looks at it, so the bank's customers stay protected.
"""

import secrets
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import audit
from app.api.admin_queries import (
    MAX_ACTIVITY,
    find_activity,
    find_failures,
    read_costs,
    read_overview,
)
from app.api.auth import refuse_if_fixed
from app.api.case_detail import read_case
from app.api.dependencies import Admin, AppSettings, Db, SignedIn
from app.api.errors import not_found
from app.api.pagination import PAGE_SIZE
from app.api.passwords import hash_password
from app.api.portal import Cursor, PageSize, SearchText, search_everything
from app.api.queries import CaseFilter, find_cases
from app.api.schemas import (
    ActivityPage,
    AdminOverview,
    AttentionFilter,
    BankFilter,
    BankList,
    BankRow,
    CaseDetail,
    CasePage,
    Costs,
    FailureList,
    GivenPassword,
    OfficerRow,
    OutcomeFilter,
    SearchResult,
    StatusFilter,
)
from app.domain.models import Bank
from app.infrastructure.db.tables import BankTenant, User, UserSession

router = APIRouter(prefix="/admin", tags=["Admin panel"])


@router.get("/overview")
async def overview(admin: Admin, db: Db) -> AdminOverview:
    """The first page: recent runs, totals over everything, and one line per bank."""
    async with db.transaction() as session:
        return await read_overview(session)


# --- Banks and officers ---------------------------------------------------------------------


@router.get("/banks")
async def list_banks(admin: Admin, db: Db) -> BankList:
    """Every bank with its portal status and its officers."""
    async with db.transaction() as session:
        return BankList(items=await _banks(session))


@router.post("/banks/{bank}/approve")
async def approve_bank(bank: Bank, admin: Admin, db: Db) -> BankRow:
    """Open a bank's portal. The first time, the officers who wait at this moment come in too.

    Opening a suspended bank again, or repeating the click, lets in nobody new: somebody may
    have signed up since, and nobody has looked at them yet.
    """
    async with db.transaction() as session:
        before = await session.scalar(
            select(BankTenant.status).where(BankTenant.bank == bank.value).with_for_update()
        )
        changed = await _set_bank_status(session, admin, bank, "APPROVED")
        if changed and before != "SUSPENDED":
            await session.execute(
                update(User)
                .where(User.bank == bank.value, User.role == "OFFICER", User.status == "PENDING")
                .values(status="APPROVED")
            )
        return (await _banks(session, bank))[0]


@router.post("/banks/{bank}/suspend")
async def suspend_bank(bank: Bank, admin: Admin, db: Db) -> BankRow:
    """Close a bank's portal. Its officers keep their own status for when it opens again."""
    async with db.transaction() as session:
        await _set_bank_status(session, admin, bank, "SUSPENDED")
        return (await _banks(session, bank))[0]


@router.post("/users/{user_id}/approve")
async def approve_officer(user_id: uuid.UUID, admin: Admin, db: Db) -> OfficerRow:
    """Let one officer in. They still can't enter while their bank itself isn't approved."""
    async with db.transaction() as session:
        return await _set_officer_status(session, admin, user_id, "APPROVED")


@router.post("/users/{user_id}/suspend")
async def suspend_officer(user_id: uuid.UUID, admin: Admin, db: Db) -> OfficerRow:
    """Lock one officer out, from their next request on. Their colleagues are not affected."""
    async with db.transaction() as session:
        return await _set_officer_status(session, admin, user_id, "SUSPENDED")


@router.post("/users/{user_id}/reset-password")
async def reset_password(
    user_id: uuid.UUID, admin: Admin, db: Db, settings: AppSettings
) -> GivenPassword:
    """Give an officer who forgot theirs a new password, and sign them out everywhere.

    There is no "forgot password" form for everybody: without mail we could not tell the
    officer from a stranger. The admin can, for example by calling them.
    """
    password = secrets.token_urlsafe(12)
    new_hash = await hash_password(password)
    async with db.transaction() as session:
        user = await session.scalar(
            select(User).where(User.id == user_id, User.role == "OFFICER").with_for_update()
        )
        if user is None:
            raise not_found("officer")
        refuse_if_fixed(settings, user.email)
        user.password_hash = new_hash
        await session.execute(delete(UserSession).where(UserSession.user_id == user.id))
        audit.record(session, admin.email, "PASSWORD_RESET", user.email, bank=user.bank)
    return GivenPassword(password=password)


async def _set_bank_status(session: AsyncSession, admin: SignedIn, bank: Bank, status: str) -> bool:
    """Returns whether anything changed."""
    changed = await session.scalar(
        update(BankTenant)
        .where(BankTenant.bank == bank.value, BankTenant.status != status)
        .values(status=status)
        .returning(BankTenant.bank)
    )
    if changed:
        audit.record(session, admin.email, f"BANK_{status}", bank.value)
    return changed is not None


async def _set_officer_status(
    session: AsyncSession, admin: SignedIn, user_id: uuid.UUID, status: str
) -> OfficerRow:
    """Only officers: an admin can't lock themselves out of their own panel."""
    user = await session.scalar(
        select(User).where(User.id == user_id, User.role == "OFFICER").with_for_update()
    )
    if user is None:
        raise not_found("officer")
    if user.status != status:
        user.status = status
        audit.record(session, admin.email, f"OFFICER_{status}", user.email, bank=user.bank)
    return _officer(user)


async def _banks(session: AsyncSession, only: Bank | None = None) -> list[BankRow]:
    """All banks with their officers, or only one. Two queries, however many banks there are."""
    tenants = select(BankTenant).order_by(BankTenant.name)
    officers = select(User).where(User.role == "OFFICER").order_by(User.created_at, User.email)
    if only:
        tenants = tenants.where(BankTenant.bank == only.value)
        officers = officers.where(User.bank == only.value)
    fresh = {"populate_existing": True}  # the statuses may just have changed
    people = list(await session.scalars(officers, execution_options=fresh))
    return [
        BankRow(
            bank=tenant.bank,
            name=tenant.name,
            status=tenant.status,
            officers=[_officer(user) for user in people if user.bank == tenant.bank],
        )
        for tenant in await session.scalars(tenants, execution_options=fresh)
    ]


def _officer(user: User) -> OfficerRow:
    """The parts of a user that the panel shows. The password hash never leaves the database."""
    return OfficerRow(
        id=user.id,
        name=user.name,
        email=user.email,
        status=user.status,
        created_at=user.created_at,
    )


# --- Watching ---------------------------------------------------------------------------


@router.get("/activity")
async def activity(
    admin: Admin,
    db: Db,
    bank: BankFilter = None,
    cursor: Cursor = None,
    limit: Annotated[int, Query(ge=1, le=MAX_ACTIVITY)] = PAGE_SIZE,
) -> ActivityPage:
    """Every recorded step of every case, newest first."""
    async with db.transaction() as session:
        return await find_activity(session, admin.viewer, bank, cursor, limit)


@router.get("/failures")
async def failures(admin: Admin, db: Db) -> FailureList:
    """What went wrong or needed another try, and whether it is settled by now."""
    async with db.transaction() as session:
        return FailureList(items=await find_failures(session))


@router.get("/health")
async def health(admin: Admin, request: Request) -> dict[str, Any]:
    """How the loops, the queue, the database and the models are doing, in detail."""
    return await request.app.state.health_snapshot()


@router.get("/costs")
async def costs(admin: Admin, db: Db) -> Costs:
    """What the language models cost: in total, by model, by purpose and for each case."""
    async with db.transaction() as session:
        return await read_costs(session, admin.viewer)


# --- Cases of all banks -------------------------------------------------------------------


@router.get("/cases")
async def list_cases(
    admin: Admin,
    db: Db,
    status: StatusFilter = None,
    attention: AttentionFilter = None,
    outcome: OutcomeFilter = None,
    bank: BankFilter = None,
    q: SearchText = "",
    cursor: Cursor = None,
    limit: PageSize = PAGE_SIZE,
) -> CasePage:
    """Cases of all banks, filtered like in the portal and also by bank."""
    wanted = CaseFilter(status, attention, outcome, bank, q.strip() or None)
    async with db.transaction() as session:
        return await find_cases(session, admin.viewer, wanted, cursor, limit)


@router.get("/cases/{case_id}")
async def show_case(case_id: uuid.UUID, admin: Admin, db: Db) -> CaseDetail:
    """One case of any bank, without customers' names and messages."""
    async with db.transaction() as session:
        case = await read_case(session, admin.viewer, case_id)
    if case is None:
        raise not_found("case")
    return case


@router.get("/search")
async def search(admin: Admin, db: Db, q: SearchText = "") -> SearchResult:
    """The same search box as in the portal, over all banks. It finds no messages."""
    async with db.transaction() as session:
        return await search_everything(session, admin, q)
