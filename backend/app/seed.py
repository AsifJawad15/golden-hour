"""The first rows a fresh database needs: the five banks, one admin and two officers.

Runs at every start and is safe to repeat, also from two processes at once. It only
fills in what is missing. In particular it never undoes what the admin decided in the
panel: a bank or officer suspended there stays suspended after a restart.
"""

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.banks import BANK_NAMES
from app.api.passwords import hash_password, password_matches
from app.config import Settings
from app.domain.models import Bank
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import BankTenant, User, UserSession


async def seed_first_users(db: Database, settings: Settings) -> None:
    """Create the bank tenants, and each first user whose email and password are set."""
    async with db.transaction() as session:
        for bank, name in BANK_NAMES.items():
            await session.execute(
                insert(BankTenant).values(bank=bank.value, name=name).on_conflict_do_nothing()
            )

    await _ensure_user(db, settings.admin_email, settings.admin_password, "Administrator", None)
    for bank, email, password in (
        (Bank.BCB, settings.bcb_email, settings.bcb_password),
        (Bank.NEON, settings.neon_email, settings.neon_password),
    ):
        await _ensure_user(db, email, password, f"{BANK_NAMES[bank]} fraud desk", bank)


async def _ensure_user(
    db: Database, email: str, password: str, name: str, bank: Bank | None
) -> None:
    """Create one first user, or bring their password up to date with the settings."""
    email = email.strip().lower()
    if not email or not password:
        return

    async with db.transaction() as session:
        user = await session.scalar(select(User).where(User.email == email))
    if user is None:
        await _create_user(db, email, await hash_password(password), name, bank)
    elif not await password_matches(password, user.password_hash):
        await _replace_password(db, user, await hash_password(password))


async def _create_user(
    db: Database, email: str, password_hash: str, name: str, bank: Bank | None
) -> None:
    """Add the user with access already given. Loses quietly if another process was faster."""
    async with db.transaction() as session:
        await session.execute(
            insert(User)
            .values(
                email=email,
                name=name,
                password_hash=password_hash,
                role="OFFICER" if bank else "ADMIN",
                bank=bank.value if bank else None,
                status="APPROVED",
            )
            .on_conflict_do_nothing(index_elements=[User.email])
        )
        if bank:
            await _open_portal_of_new_bank(session, bank)


async def _open_portal_of_new_bank(session: AsyncSession, bank: Bank) -> None:
    """Approve the seeded officer's bank, but never one that the admin suspended."""
    await session.execute(
        update(BankTenant)
        .where(BankTenant.bank == bank.value, BankTenant.status.in_(("NONE", "PENDING")))
        .values(status="APPROVED")
    )


async def _replace_password(db: Database, user: User, password_hash: str) -> None:
    """A changed password also ends the sessions opened with the old one."""
    async with db.transaction() as session:
        await session.execute(
            update(User).where(User.id == user.id).values(password_hash=password_hash)
        )
        await session.execute(delete(UserSession).where(UserSession.user_id == user.id))
