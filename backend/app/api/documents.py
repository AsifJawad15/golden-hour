"""Bank documents for reading: the bank's own, the city's, and those without any force.

Nobody can change a document here. Another bank's documents are not listed: its rules
apply only to its own accounts, so they would only confuse an officer.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.banks import RULE_ISSUERS
from app.api.document_status import DocumentFacts, city_today, replacements, status_of
from app.api.schemas import DocumentRow, DocumentView
from app.api.visibility import Viewer, concerns_viewer
from app.domain.models import CITY_OFFICE
from app.infrastructure.db.tables import BankDocument, Case, DocumentWithdrawal, Run


@dataclass(frozen=True, slots=True)
class _Library:
    """The documents of this moment: the lasting library plus the changes of the latest run."""

    rows: dict[str, DocumentRow]
    run_ids: tuple[object, ...]


async def find_documents(
    session: AsyncSession, viewer: Viewer, query: str | None = None, limit: int = 500
) -> list[DocumentRow]:
    """The documents this viewer can read, all of them or only those that contain `query`."""
    library = await _load_library(session, viewer)
    if not query:
        return list(library.rows.values())[:limit]
    matches = await session.scalars(
        select(BankDocument.document_id)
        .where(
            is_readable(viewer),
            _belongs_to(library),
            or_(
                BankDocument.document_id.icontains(query, autoescape=True),
                BankDocument.title.icontains(query, autoescape=True),
                BankDocument.body.icontains(query, autoescape=True),
            ),
        )
        .limit(limit)
    )
    found = set(matches)
    return [row for document_id, row in library.rows.items() if document_id in found]


async def read_document(
    session: AsyncSession, viewer: Viewer, document_id: str, case_id: uuid.UUID | None = None
) -> DocumentView | None:
    """One document with its text, or None when this viewer can't read it.

    With a case, it is the version that counted in the night of that case: two nights can
    bring different changes under the same document number.
    """
    library = await _load_library(session, viewer)
    night = await _night_of(session, viewer, case_id) if case_id else None
    if night and night not in library.run_ids:
        changed = await _from_an_earlier_night(session, viewer, document_id, night)
        if changed:
            return changed
    row = library.rows.get(document_id)
    if row is None:
        return await _from_an_earlier_night(session, viewer, document_id)
    body = await session.scalar(
        select(BankDocument.body)
        .where(BankDocument.document_id == document_id, _belongs_to(library))
        .order_by(BankDocument.run_id.nulls_last())
        .limit(1)
    )
    return DocumentView(**row.model_dump(), body=body or "")


async def _night_of(session: AsyncSession, viewer: Viewer, case_id: uuid.UUID) -> uuid.UUID | None:
    """The run a case belongs to, if this viewer may know about the case."""
    return await session.scalar(
        select(Case.run_id).where(Case.id == case_id, concerns_viewer(viewer, Case.id))
    )


async def _from_an_earlier_night(
    session: AsyncSession, viewer: Viewer, document_id: str, night: uuid.UUID | None = None
) -> DocumentView | None:
    """A rule change belongs to one night only, but the cases of that night still link to it.

    Without a given night, the latest version counts.
    """
    found = await session.scalar(
        select(BankDocument)
        .join(Run, Run.id == BankDocument.run_id)
        .where(
            BankDocument.document_id == document_id,
            is_readable(viewer),
            Run.id == night if night else true(),
        )
        .order_by(Run.created_at.desc())
        .limit(1)
    )
    if found is None:
        return None
    return DocumentView(
        document_id=found.document_id,
        issuer=found.issuer,
        title=found.title,
        effective=found.effective,
        in_force=False,
        note="A rule change of an earlier night. It counted for that night only.",
        body=found.body,
    )


async def _load_library(session: AsyncSession, viewer: Viewer) -> _Library:
    """Work out for every readable document whether it counts today.

    The texts are not loaded here. They are long, and a list doesn't show them.
    """
    run = await session.scalar(select(Run).order_by(Run.created_at.desc()).limit(1))
    library = _Library(rows={}, run_ids=(run.id,) if run else ())
    found = await session.execute(
        select(
            BankDocument.document_id,
            BankDocument.issuer,
            BankDocument.title,
            BankDocument.effective,
            BankDocument.replaces,
        )
        .where(is_readable(viewer), _belongs_to(library))
        .order_by(BankDocument.issuer, BankDocument.effective.desc(), BankDocument.document_id)
    )
    withdrawn: set[str] = set()
    if run:
        withdrawn = set(
            await session.scalars(
                select(DocumentWithdrawal.document_id).where(DocumentWithdrawal.run_id == run.id)
            )
        )
    documents = [DocumentFacts(*row) for row in found]
    today = city_today(run, datetime.now(UTC))
    replaced_by = replacements(documents, today)
    for document in documents:
        in_force, note = status_of(document, today, replaced_by, withdrawn)
        library.rows[document.document_id] = DocumentRow(
            document_id=document.document_id,
            issuer=document.issuer,
            title=document.title,
            effective=document.effective,
            in_force=in_force,
            note=note,
        )
    return library


def is_readable(viewer: Viewer) -> ColumnElement[bool]:
    """SQL condition: the bank's own documents, the city's, and those without any force."""
    if viewer.is_admin:
        return true()
    return or_(
        BankDocument.issuer.in_((viewer.bank, CITY_OFFICE)),
        BankDocument.issuer.not_in(RULE_ISSUERS),
    )


def _belongs_to(library: _Library) -> ColumnElement[bool]:
    """SQL condition: the lasting library, and changes made in the latest run only."""
    return or_(BankDocument.run_id.is_(None), BankDocument.run_id.in_(library.run_ids))
