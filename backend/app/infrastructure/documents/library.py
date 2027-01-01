"""`DocumentLibrary` implements `application.ports.RuleLibrary` on top of Postgres.

It answers two kinds of question about bank documents, and keeps them strictly apart:

- `policies`: which rules exist. Freezes depend on them, so they come only from bank
  documents whose rules were proven word for word (see `rule_checks`).
- `passages`: which text may answer a customer. Bank notices written in our own portal
  belong here and only here. No path in this file leads from a notice to a policy.

The library itself was prepared once (scripts/prepare_documents.py), because the city
promises the same documents everywhere. `load` copies it into the database at startup.
A rule change belongs to one run: it is read when it happens and stored under that run.
"""

import asyncio
import hashlib
import json
import logging
import uuid
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ports import CallContext, Passage, RuleChange
from app.domain.models import CITY_OFFICE, Bank, FreezeKind, Policy
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import BankDocument, DocumentWithdrawal, Notice
from app.infrastructure.documents.policy_json import policy_from_json, policy_to_json
from app.infrastructure.documents.rule_checks import empty_policy
from app.infrastructure.documents.rule_patterns import update_by_patterns
from app.infrastructure.documents.rule_reader import RuleReader
from app.infrastructure.documents.search import (
    Chunk,
    best_chunks,
    make_chunk,
    split_into_chunks,
    working_week,
)
from app.infrastructure.documents.source import OFFICIAL_ISSUERS, SourceDocument
from app.infrastructure.llm.pdf import text_layer, typed_part
from app.infrastructure.llm.reader import LlmReader

log = logging.getLogger(__name__)

PREPARED_LIBRARY = Path(__file__).parent / "prepared" / "library.json"
CITY_ZONE = timezone(timedelta(hours=6))  # the database hands times back in UTC
MOST_RUNS_IN_MEMORY = 16
MOST_NOTICES = 3  # always offered to the model, even when they share no word with the question

# How a policy was established, stored next to it as `checked_by`.
BY_MODEL = "model+quotes"
BY_TEAM = "team"
BY_PATTERNS = "patterns, uncertain"


@dataclass(slots=True)
class _RunView:
    """Everything one run needs from the library, kept in memory until a rule changes."""

    documents: dict[str, SourceDocument]
    policies: list[Policy]
    withdrawn: dict[str, datetime]


class DocumentLibrary:
    """The bank documents of every run: rules for freezes, texts for questions."""

    def __init__(self, db: Database, reader: LlmReader, prepared: Path = PREPARED_LIBRARY) -> None:
        """Shares the reader's queue of models, so that one limit covers all calls."""
        self._db = db
        self._rules = RuleReader(reader.router)
        self._prepared = prepared
        self._views: OrderedDict[uuid.UUID, _RunView] = OrderedDict()
        self._views_lock = asyncio.Lock()
        self._chunks: dict[str, list[Chunk]] = {}  # by content hash: equal text, equal pieces

    # --- Startup ----------------------------------------------------------------------------

    async def load(self) -> int:
        """Copies the prepared library into the database. Safe to repeat; returns the changes."""
        text = await asyncio.to_thread(self._prepared.read_text, encoding="utf-8")
        rows = [_library_row(entry) for entry in json.loads(text)["documents"]]
        async with self._db.transaction() as session:
            known = await session.execute(
                select(BankDocument.document_id, BankDocument.content_hash).where(
                    BankDocument.run_id.is_(None)
                )
            )
            hashes = {document_id: content_hash for document_id, content_hash in known}
            changed = [r for r in rows if hashes.get(r["document_id"]) != r["content_hash"]]
            for row in changed:
                await _store_document(session, row)
        if changed:
            async with self._views_lock:
                self._views.clear()
        log.info("bank documents ready", extra={"documents": len(rows), "changed": len(changed)})
        return len(changed)

    # --- Rules ------------------------------------------------------------------------------

    async def policies(self, run_id: uuid.UUID) -> list[Policy]:
        """The library plus this run's changes, with `withdrawn_at` filled in.

        Also contains documents about freezes from issuers without authority, as policies
        without any rule, so that the record can say why they were set aside.
        """
        return list((await self._view(run_id)).policies)

    async def apply_change(self, run_id: uuid.UUID, change: RuleChange, ctx: CallContext) -> Policy:
        """Reads the new document and stores it, and the withdrawal, for this run only.

        Safe to repeat: a change that is already stored is not read a second time.
        """
        document = await self._received(change, ctx)
        row_hash = _hash_of_text(document.body, document.document_id)
        if known := await self._already_applied(run_id, document.document_id, row_hash):
            return known
        before = {p.document_id: p for p in await self.policies(run_id)}
        policy, checked_by = await self._read_rules(document, before.get(change.withdrawn), ctx)
        policy = replace(policy, uncertain="uncertain" in checked_by)
        row = _row(document, policy, checked_by, row_hash) | {"run_id": run_id}
        async with self._views_lock:  # nobody may cache the old rules while we replace them
            async with self._db.transaction() as session:
                await _store_document(session, row)
                if change.withdrawn:
                    await session.execute(
                        insert(DocumentWithdrawal)
                        .values(run_id=run_id, document_id=change.withdrawn, at=change.at)
                        .on_conflict_do_nothing()
                    )
            self._views.pop(run_id, None)
        log.info(
            "rule change read",
            extra={"document": document.document_id, "checked_by": checked_by},
        )
        return policy

    async def _received(self, change: RuleChange, ctx: CallContext) -> SourceDocument:
        """The new document with its text, taken out of the PDF when there is no body."""
        text = ""
        if not change.document.get("body") and (pdf := change.document.get("pdf_bytes")):
            text = await text_layer(pdf) or await self._rules.transcribe(pdf, ctx)
            text = text or await typed_part(pdf) or ""
        return SourceDocument.from_city(change.document, pdf_text=text)

    async def _read_rules(
        self, document: SourceDocument, previous: Policy | None, ctx: CallContext
    ) -> tuple[Policy, str]:
        """The model's reading when it is proven, otherwise the old rule with clear changes."""
        if not document.is_official:
            return empty_policy(document), BY_TEAM
        if document.body:
            reading = await self._rules.read(document, previous, ctx)
            if reading.policy and reading.is_verified:
                kept = _with_parts_it_does_not_mention(reading.policy, previous)
                return _confirmable(kept), BY_MODEL
            log.warning(
                "a changed rule was not proven; using patterns",
                extra={"document": document.document_id, "problems": len(reading.problems)},
            )
        return _confirmable(update_by_patterns(document, previous)), BY_PATTERNS

    async def _already_applied(
        self, run_id: uuid.UUID, document_id: str, content_hash: str
    ) -> Policy | None:
        """The stored policy when this very document was applied to this run before."""
        async with self._db.transaction() as session:
            stored = await session.scalar(
                select(BankDocument.policy).where(
                    BankDocument.run_id == run_id,
                    BankDocument.document_id == document_id,
                    BankDocument.content_hash == content_hash,
                )
            )
        return policy_from_json(stored) if stored else None

    # --- Texts for questions ----------------------------------------------------------------

    async def passages(
        self, run_id: uuid.UUID, bank: Bank, question: str, on: datetime, limit: int = 6
    ) -> list[Passage]:
        """Best passages of documents that hold at `bank` or city-wide, and the bank's notices.

        Notices come first and are read from the database every time, so an edit in the
        portal counts for the very next question. Give `question` the caller's words plus
        the claim's `search_terms`: most documents are in another script than the question.
        """
        notices = await self._notices(bank, question)
        view = await self._view(run_id)
        pieces = [
            piece
            for document in _usable_for_answers(view, bank, on)
            for piece in self._pieces_of(document)
        ]
        own = [p for p in pieces if view.documents[p.source_id].issuer == bank]
        found = working_week(question, own)
        found += [p for p in best_chunks(question, pieces, limit) if p not in found]
        found = found[: max(2, limit - len(notices))]
        return notices + [
            Passage(piece.source_id, piece.title, _with_date(piece, view, on)) for piece in found
        ]

    async def _notices(self, bank: Bank, question: str) -> list[Passage]:
        """The bank's active notices, the best matching and then the newest first."""
        async with self._db.transaction() as session:
            rows = await session.scalars(
                select(Notice)
                .where(Notice.bank == bank, Notice.removed_at.is_(None))
                .order_by(Notice.updated_at.desc())
            )
            chunks = [make_chunk(f"NOTICE-{row.id}", row.title, row.body) for row in rows]
        ranked = best_chunks(question, chunks, MOST_NOTICES)
        ranked += [chunk for chunk in chunks if chunk not in ranked]
        return [
            Passage(chunk.source_id, chunk.title, chunk.text, is_notice=True)
            for chunk in ranked[:MOST_NOTICES]
        ]

    def _pieces_of(self, document: SourceDocument) -> list[Chunk]:
        """Cutting and counting words takes time, so each text is cut once."""
        key = _hash_of_text(document.body, document.document_id)
        if key not in self._chunks:
            self._chunks[key] = split_into_chunks(
                document.document_id, document.title, document.body
            )
        return self._chunks[key]

    # --- Memory -----------------------------------------------------------------------------

    async def _view(self, run_id: uuid.UUID) -> _RunView:
        """This run's documents and rules, from memory or from the database."""
        async with self._views_lock:
            view = self._views.get(run_id)
            if view is None:
                view = self._views[run_id] = await self._read_view(run_id)
            self._views.move_to_end(run_id)
            while len(self._views) > MOST_RUNS_IN_MEMORY:
                self._views.popitem(last=False)
            return view

    async def _read_view(self, run_id: uuid.UUID) -> _RunView:
        """Library rows plus this run's rows. On the same id, the run's own version counts."""
        async with self._db.transaction() as session:
            rows = list(
                await session.scalars(
                    select(BankDocument)
                    .where(or_(BankDocument.run_id.is_(None), BankDocument.run_id == run_id))
                    .order_by(BankDocument.run_id.is_not(None), BankDocument.document_id)
                )
            )
            gone = await session.execute(
                select(DocumentWithdrawal.document_id, DocumentWithdrawal.at).where(
                    DocumentWithdrawal.run_id == run_id
                )
            )
            withdrawn = {document_id: at for document_id, at in gone}
        latest = {row.document_id: row for row in rows}
        return _RunView(
            documents={key: _document(row) for key, row in latest.items()},
            policies=[
                policy_from_json(row.policy, withdrawn.get(key))
                for key, row in latest.items()
                if row.policy
            ],
            withdrawn=withdrawn,
        )


# --- Rules of a changed document --------------------------------------------------------


def _with_parts_it_does_not_mention(policy: Policy, previous: Policy | None) -> Policy:
    """The old document is gone as a whole, so parts the new one skips are carried over.

    Without this, a circular that only changes the evidence for freezes would leave the
    bank without a rule for releases.
    """
    if previous is None:
        return policy
    release = policy.release_rule or (
        previous.release_rule and replace(previous.release_rule, basis=policy.document_id)
    )
    return replace(
        policy,
        release_rule=release,
        usual_activity=policy.usual_activity or previous.usual_activity,
    )


def _confirmable(policy: Policy) -> Policy:
    """Every rule of a changed document says what a confirm needs, permanent ones too.

    City Notice 1, point 6: freezes made under the withdrawn rule must be confirmed again
    under the new one. When the document names no special evidence for that, a confirm
    needs what a request needs.
    """
    rules = tuple(
        replace(
            rule,
            confirm_evidence=rule.confirm_evidence or rule.evidence,
            confirm_police_report_above=rule.confirm_police_report_above
            if rule.confirm_police_report_above is not None
            else rule.police_report_above,
        )
        if rule.kind is FreezeKind.PERMANENT
        else replace(rule, confirm_evidence=rule.confirm_evidence or rule.evidence)
        for rule in policy.freeze_rules
    )
    return replace(policy, freeze_rules=rules)


# --- Which documents a question may use -------------------------------------------------


def _usable_for_answers(view: _RunView, bank: Bank, on: datetime) -> list[SourceDocument]:
    """Official documents of this bank or the city that may answer a question on that day.

    Unlike a rule, an announcement is useful before it takes effect: customers ask about a
    branch that will move next week. Such papers are kept and labelled by `_with_date`.
    They replace nothing yet.
    """
    today = on.astimezone(CITY_ZONE).date()
    ours = [
        document
        for document in view.documents.values()
        if document.issuer in OFFICIAL_ISSUERS
        and document.issuer in (bank, CITY_OFFICE)
        and document.issued <= today
        and not _is_withdrawn(view, document.document_id, on)
    ]
    replaced = {(d.replaces, d.issuer) for d in ours if d.effective <= today}
    return [d for d in ours if (d.document_id, d.issuer) not in replaced]


def _is_withdrawn(view: _RunView, document_id: str, on: datetime) -> bool:
    """True when this run withdrew the document at or before that moment."""
    at = view.withdrawn.get(document_id)
    return at is not None and at <= on


def _with_date(piece: Chunk, view: _RunView, on: datetime) -> str:
    """Says since when, or from when, the text holds. The model can then weigh two texts."""
    start = view.documents[piece.source_id].effective
    day = f"{start.day} {start:%B %Y}"
    if start > on.astimezone(CITY_ZONE).date():
        return f"(Not in force yet. Takes effect on {day}.)\n{piece.text}"
    return f"(In force since {day}.)\n{piece.text}"


# --- Rows -------------------------------------------------------------------------------


def _row(
    document: SourceDocument, policy: Policy | None, checked_by: str, content_hash: str
) -> dict[str, Any]:
    """The database row of a document, with its rules and how they were established."""
    rules = policy_to_json(policy) | {"checked_by": checked_by} if policy else None
    return {
        "document_id": document.document_id,
        "issuer": document.issuer,
        "title": document.title,
        "issued": document.issued,
        "effective": document.effective,
        "replaces": document.replaces,
        "format": document.format,
        "body": document.body,
        "content_hash": content_hash,
        "policy": rules,
    }


def _library_row(entry: dict[str, Any]) -> dict[str, Any]:
    """A row from the prepared file. The hash covers the rules too, so a correction loads."""
    whole = json.dumps(entry, ensure_ascii=False, sort_keys=True)
    columns = ("document_id", "issuer", "title", "replaces", "format", "body", "policy")
    return {name: entry[name] for name in columns} | {
        "run_id": None,
        "issued": date.fromisoformat(entry["issued"]),
        "effective": date.fromisoformat(entry["effective"]),
        "content_hash": hashlib.sha256(whole.encode()).hexdigest(),
    }


async def _store_document(session: AsyncSession, row: dict[str, Any]) -> None:
    """Inserts a document, or overwrites the one with the same id in the same place."""
    statement = insert(BankDocument).values(id=uuid.uuid4(), **row)
    await session.execute(
        statement.on_conflict_do_update(
            constraint="uq_document",
            set_={
                name: statement.excluded[name]
                for name in row
                if name not in ("run_id", "document_id")
            },
        )
    )


def _document(row: BankDocument) -> SourceDocument:
    """A database row back as the document it came from."""
    return SourceDocument(
        document_id=row.document_id,
        issuer=row.issuer,
        title=row.title,
        issued=row.issued,
        effective=row.effective,
        replaces=row.replaces,
        format=row.format,
        body=row.body,
    )


def _hash_of_text(body: str, document_id: str) -> str:
    """Identifies one version of one document."""
    return hashlib.sha256(f"{document_id}\n{body}".encode()).hexdigest()
