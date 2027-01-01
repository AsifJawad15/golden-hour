"""Who did what in the panels. Written in the same transaction as the change itself."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.tables import AuditEntry


def record(session: AsyncSession, actor: str, action: str, target: str, **detail: Any) -> None:
    """Add one line to the audit list. It is saved only if the caller's change is saved."""
    session.add(AuditEntry(actor=actor, action=action, target=target, detail=detail))
