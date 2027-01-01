"""Numbers and lists for the admin panel, counted from the records when somebody asks.

Nothing is stored as a running total: a total could drift away from the records after a
crash, and the tables are small enough to count.
"""

import uuid

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.api.pagination import decode_step_cursor, encode_cursor
from app.api.queries import HOLDING, hidden_names
from app.api.schemas import (
    ActivityPage,
    ActivityRow,
    AdminOverview,
    BankActivity,
    CaseCostRow,
    Costs,
    FailureRow,
    ModelCost,
    PurposeCost,
    RunRow,
    Totals,
)
from app.api.visibility import Redactor, Viewer
from app.infrastructure.db.tables import (
    BankTenant,
    Case,
    CaseBank,
    CaseStep,
    FreezeRecord,
    InboxEvent,
    LlmCall,
    Message,
    OutboxAction,
    Run,
)

MAX_RUNS = 20
MAX_ACTIVITY = 100
MAX_FAILURES = 100  # of each kind
MAX_CASE_COSTS = 200
LONGEST_ERROR = 300

# UNKNOWN: the bank did not answer, so the action may or may not have worked.
_ACTION_TROUBLE = ("FAILED", "UNKNOWN")


# --- Overview ---------------------------------------------------------------------------


async def read_overview(session: AsyncSession) -> AdminOverview:
    """Collect the three parts of the admin's first page."""
    return AdminOverview(
        runs=await _runs(session), totals=await _totals(session), by_bank=await _by_bank(session)
    )


async def _runs(session: AsyncSession) -> list[RunRow]:
    """The latest runs, each with its number of messages, cases and open cases."""
    messages = select(func.count()).where(Message.run_id == Run.id).scalar_subquery()
    cases = select(func.count()).where(Case.run_id == Run.id).scalar_subquery()
    open_cases = (
        select(func.count()).where(Case.run_id == Run.id, Case.status == "OPEN").scalar_subquery()
    )
    frozen = (
        select(func.coalesce(func.sum(Case.frozen_amount), 0))
        .where(Case.run_id == Run.id, Case.kind == "THEFT")
        .scalar_subquery()
    )
    found = await session.execute(
        select(Run, messages, cases, open_cases, frozen)
        .order_by(Run.created_at.desc())
        .limit(MAX_RUNS)
    )
    return [
        RunRow(
            id=run.id,
            run=run.city_run_id,
            status=run.status,
            starts_at=run.starts_at,
            ends_at=run.ends_at,
            seconds_per_minute=run.seconds_per_minute,
            connected_banks=run.connected_banks,
            messages=message_count,
            cases=case_count,
            open_cases=open_count,
            frozen_amount=frozen_amount,
            created_at=run.created_at,
        )
        for run, message_count, case_count, open_count, frozen_amount in found
    ]


async def _totals(session: AsyncSession) -> Totals:
    """Everything counted over all runs, in a single round trip to the database."""

    def count(table: type, *conditions: object):
        """A subquery that counts the rows of one table that meet the conditions."""
        return select(func.count()).select_from(table).where(*conditions).scalar_subquery()

    row = (
        await session.execute(
            select(
                count(Message),
                count(Case),
                count(Case, Case.status == "OPEN"),
                select(func.coalesce(func.sum(FreezeRecord.amount), 0))
                .where(FreezeRecord.status.in_(HOLDING))
                .scalar_subquery(),
                count(InboxEvent, InboxEvent.status == "FAILED")
                + count(OutboxAction, OutboxAction.status.in_(_ACTION_TROUBLE))
                + count(LlmCall, LlmCall.ok.is_(False)),
                select(func.coalesce(func.sum(LlmCall.cost_usd), 0)).scalar_subquery(),
            )
        )
    ).one()
    return Totals(
        messages=row[0],
        cases=row[1],
        open_cases=row[2],
        frozen_amount=row[3],
        failures=row[4],
        llm_cost_usd=float(row[5]),
    )


async def _by_bank(session: AsyncSession) -> list[BankActivity]:
    """For each bank: how many cases concern it and how much money is frozen there."""
    cases = select(func.count()).where(CaseBank.bank == BankTenant.bank).scalar_subquery()
    frozen = (
        select(func.coalesce(func.sum(FreezeRecord.amount), 0))
        .where(FreezeRecord.bank == BankTenant.bank, FreezeRecord.status.in_(HOLDING))
        .scalar_subquery()
    )
    found = await session.execute(
        select(BankTenant.bank, BankTenant.name, BankTenant.status, cases, frozen).order_by(
            BankTenant.name
        )
    )
    return [
        BankActivity(bank=bank, name=name, status=status, cases=case_count, frozen_amount=amount)
        for bank, name, status, case_count, amount in found
    ]


# --- Activity ---------------------------------------------------------------------------


async def find_activity(
    session: AsyncSession, viewer: Viewer, bank: str | None, cursor: str | None, limit: int
) -> ActivityPage:
    """Steps of all cases, newest first. With a bank: of cases that concern it, leaving out
    the steps that are about another bank's part."""
    statement = (
        select(
            CaseStep.id,
            CaseStep.recorded_at,
            Run.city_run_id,
            CaseStep.bank,
            CaseStep.case_id,
            CaseStep.title,
            CaseStep.status,
        )
        .join(Run, Run.id == CaseStep.run_id)
        .order_by(CaseStep.id.desc())
        .limit(limit + 1)
    )
    if bank:
        statement = statement.where(
            or_(CaseStep.bank == bank, CaseStep.bank.is_(None)),
            exists().where(CaseBank.case_id == CaseStep.case_id, CaseBank.bank == bank),
        )
    if cursor:
        statement = statement.where(CaseStep.id < decode_step_cursor(cursor))
    found = (await session.execute(statement)).all()
    page = found[:limit]
    clean = await _title_cleaner(session, viewer, {row.case_id for row in page})
    return ActivityPage(
        items=[
            ActivityRow(
                at=row.recorded_at,
                run=row.city_run_id,
                bank=row.bank,
                case_id=row.case_id,
                title=clean(row.case_id, row.title),
                status=row.status,
            )
            for row in page
        ],
        next=encode_cursor(page[-1].id) if len(found) > limit else None,
    )


async def _title_cleaner(session: AsyncSession, viewer: Viewer, case_ids: set[uuid.UUID]):
    """A function that removes customers' names from a text about one of these cases."""
    names = await hidden_names(session, viewer, case_ids)
    redactors = {case_id: Redactor(viewer, names[case_id]) for case_id in case_ids}
    return lambda case_id, text: redactors[case_id].text(text)


# --- Failures ---------------------------------------------------------------------------


async def find_failures(session: AsyncSession) -> list[FailureRow]:
    """What broke, and what banks refused, newest first."""
    rows = [
        *await _failed_events(session),
        *await _failed_actions(session),
        *await _refusals(session),
        *await _failed_model_calls(session),
    ]
    return sorted(rows, key=lambda row: row.at, reverse=True)


async def _failed_events(session: AsyncSession) -> list[FailureRow]:
    """Events from the city that failed, or that worked only after another try."""
    found = await session.execute(
        select(InboxEvent, Run.city_run_id)
        .join(Run, Run.id == InboxEvent.run_id)
        .where(or_(InboxEvent.status == "FAILED", InboxEvent.attempts > 1))
        .order_by(InboxEvent.id.desc())
        .limit(MAX_FAILURES)
    )
    return [
        FailureRow(
            at=event.finished_at or event.received_at,
            run=run,
            where="EVENT",
            what=_what(f"{event.kind} (event {event.n})", event.error),
            attempts=event.attempts,
            resolved=event.status == "DONE",
        )
        for event, run in found
    ]


async def _failed_actions(session: AsyncSession) -> list[FailureRow]:
    """Actions a bank didn't answer, that we gave up, or that needed another try."""
    found = await session.execute(
        select(OutboxAction, Run.city_run_id)
        .join(Run, Run.id == OutboxAction.run_id)
        .where(or_(OutboxAction.status.in_(_ACTION_TROUBLE), OutboxAction.attempts > 1))
        .order_by(OutboxAction.updated_at.desc())
        .limit(MAX_FAILURES)
    )
    return [
        FailureRow(
            at=action.updated_at,
            run=run,
            where="ACTION",
            what=_what(action.type, action.error),
            attempts=action.attempts,
            resolved=action.status == "DONE",
        )
        for action, run in found
    ]


async def _refusals(session: AsyncSession) -> list[FailureRow]:
    """Requests that reached a bank and were refused. Technically they worked.

    One counts as settled once the same case got a yes to a later request of the same kind.
    """
    later = aliased(OutboxAction)
    settled = exists().where(
        and_(
            later.created_at > OutboxAction.created_at,
            later.case_id == OutboxAction.case_id,
            later.type == OutboxAction.type,
            later.result["status"].as_string() == "ACCEPTED",
        )
    )
    found = await session.execute(
        select(OutboxAction, Run.city_run_id, settled)
        .join(Run, Run.id == OutboxAction.run_id)
        .where(OutboxAction.result["status"].as_string() == "REJECTED")
        .order_by(OutboxAction.updated_at.desc())
        .limit(MAX_FAILURES)
    )
    return [
        FailureRow(
            at=action.updated_at,
            run=run,
            where="REFUSAL",
            what=_what(action.type, (action.result or {}).get("reason")),
            attempts=action.attempts,
            resolved=is_settled,
        )
        for action, run, is_settled in found
    ]


async def _failed_model_calls(session: AsyncSession) -> list[FailureRow]:
    """A failed call counts as settled once a later one did the same job for the same case."""
    later = aliased(LlmCall)
    settled = exists().where(
        and_(
            later.id > LlmCall.id,
            later.ok,
            later.purpose == LlmCall.purpose,
            later.case_id.is_not_distinct_from(LlmCall.case_id),
            later.message_id.is_not_distinct_from(LlmCall.message_id),
        )
    )
    found = await session.execute(
        select(LlmCall, Run.city_run_id, settled)
        .outerjoin(Run, Run.id == LlmCall.run_id)
        .where(LlmCall.ok.is_(False))
        .order_by(LlmCall.id.desc())
        .limit(MAX_FAILURES)
    )
    return [
        FailureRow(
            at=call.at,
            run=run,
            where="MODEL_CALL",
            what=_what(f"{call.purpose} with {call.model}", call.error),
            attempts=1,
            resolved=is_settled,
        )
        for call, run, is_settled in found
    ]


def _what(subject: str, error: str | None) -> str:
    """One line for the screen. Only the error's last line: above it may be a stack trace."""
    lines = (error or "").strip().splitlines()
    return f"{subject}: {lines[-1].strip()[:LONGEST_ERROR]}" if lines else subject


# --- Cost ---------------------------------------------------------------------------------


async def read_costs(session: AsyncSession, viewer: Viewer) -> Costs:
    """Add up the cost of all model calls, grouped in the ways the panel shows it."""
    cost = func.coalesce(func.sum(LlmCall.cost_usd), 0)
    models = await session.execute(
        select(
            LlmCall.model,
            func.count(),
            func.count().filter(LlmCall.ok.is_(False)),
            func.sum(LlmCall.input_tokens),
            func.sum(LlmCall.output_tokens),
            cost,
        )
        .group_by(LlmCall.model)
        .order_by(cost.desc(), LlmCall.model)
    )
    purposes = await session.execute(
        select(LlmCall.purpose, func.count(), cost)
        .group_by(LlmCall.purpose)
        .order_by(cost.desc(), LlmCall.purpose)
    )
    calls, total, shared = (
        await session.execute(
            select(
                func.count(),
                cost,
                func.coalesce(func.sum(LlmCall.cost_usd).filter(LlmCall.case_id.is_(None)), 0),
            )
        )
    ).one()
    return Costs(
        total_usd=float(total),
        calls=calls,
        by_model=[
            ModelCost(
                model=model,
                calls=count,
                failed=failed,
                input_tokens=read,
                output_tokens=written,
                cost_usd=float(usd),
            )
            for model, count, failed, read, written, usd in models
        ],
        by_purpose=[
            PurposeCost(purpose=purpose, calls=count, cost_usd=float(usd))
            for purpose, count, usd in purposes
        ],
        by_case=await _costs_by_case(session, viewer),
        shared_usd=float(shared),
    )


async def _costs_by_case(session: AsyncSession, viewer: Viewer) -> list[CaseCostRow]:
    """The most expensive cases first, each with its cost as one number."""
    cost = func.sum(LlmCall.cost_usd)
    found = (
        await session.execute(
            select(Case.id, Case.title, func.count(), cost)
            .join(LlmCall, LlmCall.case_id == Case.id)
            .group_by(Case.id)
            .order_by(cost.desc(), Case.id)
            .limit(MAX_CASE_COSTS)
        )
    ).all()
    clean = await _title_cleaner(session, viewer, {row[0] for row in found})
    return [
        CaseCostRow(case_id=case_id, title=clean(case_id, title), calls=calls, cost_usd=float(usd))
        for case_id, title, calls, usd in found
    ]
