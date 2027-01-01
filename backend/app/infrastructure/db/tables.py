"""Database schema. Postgres is the only source of truth; memory is disposable.

Three groups:
  1. Run machinery  - Run, InboxEvent, OutboxAction: survive duplicates and restarts.
  2. Case records   - Case, CaseStep, Evidence, ...: what an officer reviews.
  3. Product        - User, BankTenant, Notice, Correction: the SaaS side.

City ids (R-1, K-1, MSG-9) repeat between runs, so every table uses our own run id.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Parent of all tables. It maps Python types to Postgres types in one place."""

    type_annotation_map = {
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
        uuid.UUID: Uuid,
    }


# --- 1. Run machinery -------------------------------------------------------------------


class Run(Base):
    """One play of a problem. `id` is ours because the city reuses names like R-1."""

    __tablename__ = "runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    city_url: Mapped[str]
    city_run_id: Mapped[str]
    status: Mapped[str] = mapped_column(default="JOINING")  # JOINING | RUNNING | ENDED
    starts_at: Mapped[datetime | None]  # city time
    ends_at: Mapped[datetime | None]  # city time
    seconds_per_minute: Mapped[int | None]
    clock_started_at: Mapped[datetime | None]  # real time at the moment of starts_at
    connected_banks: Mapped[list[Any]] = mapped_column(default=list)
    # Document id -> how long its temporary freezes really last, when the bank's system ends
    # them sooner than the document says. Learned during the run.
    real_minutes: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_runs_city", "city_url", "city_run_id", "created_at"),)


class InboxEvent(Base):
    """Every event the city sent, stored before we answer 200."""

    __tablename__ = "inbox_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"))
    n: Mapped[int]
    kind: Mapped[str]
    payload: Mapped[dict[str, Any]]  # phone numbers are masked before storing
    payload_hash: Mapped[str]
    status: Mapped[str] = mapped_column(default="PENDING")  # PENDING | WORKING | DONE | FAILED
    attempts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]

    __table_args__ = (
        UniqueConstraint("run_id", "n", name="uq_inbox_run_n"),
        Index("ix_inbox_status", "status", "run_id", "n"),
    )


class OutboxAction(Base):
    """An action we decided on, stored before sending, so a crash never loses or repeats it."""

    __tablename__ = "outbox_actions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"))
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"))
    type: Mapped[str]  # REQUEST_FREEZE, ASK_CALLER, ...
    params: Mapped[dict[str, Any]]
    idempotency_key: Mapped[str]
    # QUEUED -> STARTED -> DONE. UNKNOWN = the bank did not answer. FAILED = gave up.
    status: Mapped[str] = mapped_column(default="QUEUED")
    city_action_id: Mapped[str | None]
    ready_at: Mapped[datetime | None]  # city time
    result: Mapped[dict[str, Any] | None]
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("run_id", "idempotency_key", name="uq_outbox_key"),
        Index("ix_outbox_due", "status", "next_attempt_at"),
        Index("ix_outbox_city_action", "run_id", "city_action_id"),
    )


# --- 2. Case records ----------------------------------------------------------------------


class Message(Base):
    """A customer's message, what we understood from it, and our reply if it needed no case."""

    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"))
    city_message_id: Mapped[str]
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cases.id"))
    bank: Mapped[str]
    customer_id: Mapped[str]
    customer_name: Mapped[str]
    customer_accounts: Mapped[list[Any]]
    text: Mapped[str] = mapped_column(Text)  # phone numbers masked
    transfer_ref: Mapped[str | None]
    attachments: Mapped[list[Any]] = mapped_column(default=list)
    claim: Mapped[dict[str, Any] | None]  # domain.models.Claim as JSON
    reply: Mapped[str | None] = mapped_column(Text)
    reply_sources: Mapped[list[Any]] = mapped_column(default=list)  # documents and notices used
    at: Mapped[datetime]  # city time

    __table_args__ = (
        UniqueConstraint("run_id", "city_message_id", name="uq_message_run"),
        Index("ix_messages_case", "case_id"),
        Index("ix_messages_bank", "bank", "at"),
    )


class Case(Base):
    """One matter. `state` holds the workflow's working memory so it can resume anywhere."""

    __tablename__ = "cases"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"))
    city_case_id: Mapped[str | None]
    kind: Mapped[str]  # THEFT | RELEASE | OTHER
    status: Mapped[str] = mapped_column(default="OPEN")  # OPEN | CLOSED
    outcome: Mapped[str | None]
    title: Mapped[str] = mapped_column(default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    band: Mapped[str | None]  # HIGH | MIDDLE | LOW
    score: Mapped[int | None]
    urgent: Mapped[bool] = mapped_column(default=False)
    unsure: Mapped[list[Any]] = mapped_column(default=list)  # plain sentences
    disputed_transfer: Mapped[str | None]
    victim_account: Mapped[str | None]
    stolen_amount: Mapped[int] = mapped_column(default=0)
    frozen_amount: Mapped[int] = mapped_column(default=0)
    cashed_out_amount: Mapped[int] = mapped_column(default=0)
    message_to_caller: Mapped[str | None] = mapped_column(Text)
    report_to_bank: Mapped[str | None] = mapped_column(Text)
    state: Mapped[dict[str, Any]] = mapped_column(default=dict)
    opened_at: Mapped[datetime]  # city time
    closed_at: Mapped[datetime | None]  # city time
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        UniqueConstraint("run_id", "city_case_id", name="uq_case_city"),
        Index("ix_cases_run", "run_id", "status"),
        Index("ix_cases_newest", "created_at", "id"),
        Index("ix_cases_transfer", "run_id", "disputed_transfer"),
    )


class CaseBank(Base):
    """Which banks a case concerns. The portal's visibility rule reads only this table."""

    __tablename__ = "case_banks"

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), primary_key=True)
    bank: Mapped[str] = mapped_column(primary_key=True)
    why: Mapped[str]  # CALLER | ACCOUNT

    __table_args__ = (Index("ix_case_banks_bank", "bank", "case_id"),)


class CaseStep(Base):
    """Append-only record: every step in order, with its time, reason and result."""

    __tablename__ = "case_steps"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"))
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"))
    # MESSAGE | LOOKUP | TRACE | ASSESSMENT | RULE | ACTION | RESULT | DECISION | LINK | CLOSE
    kind: Mapped[str]
    title: Mapped[str]
    detail: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(default="OK")  # OK | WAITING | FAILED | UNSURE
    bank: Mapped[str | None]  # the bank this step is about, None = the case as a whole
    documents: Mapped[list[Any]] = mapped_column(default=list)  # document ids
    evidence: Mapped[list[Any]] = mapped_column(default=list)  # evidence ids
    unsure: Mapped[list[Any]] = mapped_column(default=list)  # plain sentences
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    city_at: Mapped[datetime]
    recorded_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_steps_case", "case_id", "id"),)


class Evidence(Base):
    """Something that supports a request: a transfer, a statement, a file or an approval."""

    __tablename__ = "evidence"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"))
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"))
    evidence_id: Mapped[str]  # the city's id: TX-, ST-, AP-, F- or an account id
    kind: Mapped[str]  # domain.models.EvidenceKind
    info: Mapped[str | None]  # domain.models.CallerInfo
    account_id: Mapped[str | None]
    text: Mapped[str] = mapped_column(Text, default="")  # phone numbers masked
    facts: Mapped[dict[str, Any]] = mapped_column(default=dict)  # what was read out of it
    at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("case_id", "evidence_id", name="uq_evidence"),)


class CaseAccount(Base):
    """What we concluded about each account in a case, with the scored reasons."""

    __tablename__ = "case_accounts"

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), primary_key=True)
    account_id: Mapped[str] = mapped_column(primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"))
    bank: Mapped[str]
    role: Mapped[str]  # VICTIM | SUSPECT | INNOCENT
    stolen_resting: Mapped[int] = mapped_column(default=0)
    score: Mapped[int | None]
    band: Mapped[str | None]
    reasons: Mapped[list[Any]] = mapped_column(default=list)

    __table_args__ = (Index("ix_case_accounts_account", "run_id", "account_id"),)


class MoneyHop(Base):
    """One transfer that carried stolen money. Drawn as the money map."""

    __tablename__ = "money_hops"

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), primary_key=True)
    transfer_ref: Mapped[str] = mapped_column(primary_key=True)
    from_account: Mapped[str]
    from_bank: Mapped[str]
    to_account: Mapped[str]
    to_bank: Mapped[str]
    amount: Mapped[int]
    stolen_amount: Mapped[int]
    depth: Mapped[int]
    at: Mapped[datetime]


class FreezeRecord(Base):
    """A freeze that a bank accepted for one of our cases."""

    __tablename__ = "freezes"

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    freeze_id: Mapped[str] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"))
    account_id: Mapped[str]
    bank: Mapped[str]
    amount: Mapped[int]
    kind: Mapped[str]
    status: Mapped[str]
    basis: Mapped[str | None]
    expires_at: Mapped[datetime | None]  # city time, temporary freezes only
    created_at: Mapped[datetime]  # city time
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("ix_freezes_bank", "bank", "status"),
        Index("ix_freezes_case", "case_id"),
    )


class CaseLink(Base):
    """Two cases whose stolen money reached the same suspect account."""

    __tablename__ = "case_links"

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), primary_key=True)
    linked_case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), primary_key=True)
    account_id: Mapped[str] = mapped_column(primary_key=True)


class LlmCall(Base):
    """One call to a language model, for cost and debugging. Holds no message text."""

    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("runs.id"))
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cases.id"))
    message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    # READ_MESSAGE | READ_FILE | JUDGE_STORY | SAME_MATTER | ANSWER | READ_RULE
    purpose: Mapped[str]
    model: Mapped[str]
    prompt_version: Mapped[str]
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=Decimal(0))
    latency_ms: Mapped[int] = mapped_column(default=0)
    ok: Mapped[bool] = mapped_column(default=True)
    error: Mapped[str | None] = mapped_column(String(300))
    at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_llm_case", "case_id"), Index("ix_llm_message", "message_id"))


class BankDocument(Base):
    """A bank document. `run_id` is empty for the library, set for a mid-run rule change."""

    __tablename__ = "bank_documents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("runs.id"))
    document_id: Mapped[str]
    issuer: Mapped[str]
    title: Mapped[str]
    issued: Mapped[date]
    effective: Mapped[date]
    replaces: Mapped[str | None]
    format: Mapped[str]  # TEXT | PDF
    body: Mapped[str] = mapped_column(Text, default="")  # text, or what was read from the PDF
    content_hash: Mapped[str]
    policy: Mapped[dict[str, Any] | None]  # domain.models.Policy as JSON, None = no rules in it

    __table_args__ = (
        UniqueConstraint(
            "run_id", "document_id", name="uq_document", postgresql_nulls_not_distinct=True
        ),
        Index("ix_documents_issuer", "issuer"),
    )


class DocumentWithdrawal(Base):
    """A document that a rule change withdrew, in one run only."""

    __tablename__ = "document_withdrawals"

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    document_id: Mapped[str] = mapped_column(primary_key=True)
    at: Mapped[datetime]


# --- 3. Product -----------------------------------------------------------------------------


class BankTenant(Base):
    """A bank's subscription to the portal. It never affects how cases are handled."""

    __tablename__ = "bank_tenants"

    bank: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    status: Mapped[str] = mapped_column(default="NONE")  # NONE | PENDING | APPROVED | SUSPENDED
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class User(Base):
    """An admin or a bank officer. Each officer is approved separately from their bank."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    password_hash: Mapped[str]
    role: Mapped[str]  # ADMIN | OFFICER
    bank: Mapped[str | None] = mapped_column(ForeignKey("bank_tenants.bank"))
    status: Mapped[str] = mapped_column(default="PENDING")  # PENDING | APPROVED | SUSPENDED
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class UserSession(Base):
    """A signed-in browser. Stored here, not in a token, so access can end at once."""

    __tablename__ = "user_sessions"

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Notice(Base):
    """A bank's own short message. Used to answer questions, never to allow a freeze."""

    __tablename__ = "notices"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    bank: Mapped[str]
    title: Mapped[str]
    body: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    removed_at: Mapped[datetime | None]

    __table_args__ = (Index("ix_notices_bank", "bank"),)


class Correction(Base):
    """An officer says a decision was wrong and why. Later similar cases use it."""

    __tablename__ = "corrections"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"))
    bank: Mapped[str]
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    account_id: Mapped[str | None]  # None = the whole case
    verdict: Mapped[str]  # SHOULD_FREEZE | SHOULD_NOT_FREEZE
    reason: Mapped[str] = mapped_column(Text)
    signals: Mapped[list[Any]]  # reason codes of the corrected decision, used to match
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_corrections_case", "case_id"),)


class AuditEntry(Base):
    """Who did what in the panels: approvals, suspensions, notices, failed sign-ins."""

    __tablename__ = "audit_entries"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor: Mapped[str]
    action: Mapped[str]
    target: Mapped[str]
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    at: Mapped[datetime] = mapped_column(server_default=func.now())
