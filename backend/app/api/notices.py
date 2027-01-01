"""A bank's own short messages, such as new opening hours.

They help to answer customers' questions and can never allow a freeze. Every statement
here carries the officer's bank, so another bank's notice can't be reached by its id.
Removing only marks the row: an answer already given on its basis must stay explainable.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import audit
from app.api.dependencies import SignedIn
from app.api.errors import not_found
from app.api.schemas import NoticeInput, NoticeView
from app.api.visibility import Viewer
from app.infrastructure.db.tables import Notice, User

MAX_NOTICES = 200


async def find_notices(
    session: AsyncSession, viewer: Viewer, query: str | None = None, limit: int = MAX_NOTICES
) -> list[NoticeView]:
    """Notices that are still in use, last changed first. The admin sees those of all banks."""
    statement = (
        select(Notice, User.name)
        .join(User, User.id == Notice.created_by)
        .where(Notice.removed_at.is_(None))
        .order_by(Notice.updated_at.desc(), Notice.id)
        .limit(limit)
    )
    if not viewer.is_admin:
        statement = statement.where(Notice.bank == viewer.bank)
    if query:
        statement = statement.where(
            or_(
                Notice.title.icontains(query, autoescape=True),
                Notice.body.icontains(query, autoescape=True),
            )
        )
    return [_view(notice, author) for notice, author in await session.execute(statement)]


async def add_notice(session: AsyncSession, officer: SignedIn, form: NoticeInput) -> NoticeView:
    """Publish a notice for the officer's own bank. The next answer can already use it."""
    notice = Notice(bank=officer.bank, title=form.title, body=form.body, created_by=officer.user_id)
    session.add(notice)
    await session.flush()
    _audit(session, officer, "NOTICE_ADDED", notice)
    return _view(notice, officer.name)


async def change_notice(
    session: AsyncSession, officer: SignedIn, notice_id: uuid.UUID, form: NoticeInput
) -> NoticeView:
    """Replace the title and text of a notice. Its first author stays on record."""
    notice, author = await _own_notice(session, officer, notice_id)
    _audit(session, officer, "NOTICE_CHANGED", notice, before=notice.title)
    notice.title, notice.body = form.title, form.body
    notice.updated_at = datetime.now(UTC)
    return _view(notice, author)


async def remove_notice(session: AsyncSession, officer: SignedIn, notice_id: uuid.UUID) -> None:
    """Take a notice out of use."""
    notice, _ = await _own_notice(session, officer, notice_id)
    notice.removed_at = datetime.now(UTC)
    _audit(session, officer, "NOTICE_REMOVED", notice)


async def _own_notice(
    session: AsyncSession, officer: SignedIn, notice_id: uuid.UUID
) -> tuple[Notice, str]:
    """Load a notice for changing it, and lock it so that two edits can't mix.

    Another bank's notice and a removed one both count as not found.
    """
    found = await session.execute(
        select(Notice, User.name)
        .join(User, User.id == Notice.created_by)
        .where(Notice.id == notice_id, Notice.bank == officer.bank, Notice.removed_at.is_(None))
        .with_for_update(of=Notice)
    )
    row = found.first()
    if row is None:
        raise not_found("notice")
    return row[0], row[1]


def _audit(
    session: AsyncSession, officer: SignedIn, action: str, notice: Notice, **detail: str
) -> None:
    """Record who changed which notice, and for which bank."""
    audit.record(session, officer.email, action, str(notice.id), bank=officer.bank, **detail)


def _view(notice: Notice, author: str) -> NoticeView:
    """A notice as the portal shows it."""
    return NoticeView(
        id=notice.id,
        title=notice.title,
        body=notice.body,
        created_at=notice.created_at,
        updated_at=notice.updated_at,
        by=author,
    )
