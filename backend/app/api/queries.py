"""Finding cases, freezes and search hits, always inside what the viewer may see.

These queries run next to a live run, so each list costs a fixed number of them, however
long the list is: one for the rows, then one each for banks, cost and hidden names.
"""

import uuid
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, false, func, or_, select, true, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.api.banks import BANK_BY_PREFIX
from app.api.pagination import PAGE_SIZE, decode_case_cursor, encode_cursor
from app.api.schemas import AccountHit, CasePage, CaseRow, FreezeRow, MessageHit
from app.api.visibility import Redactor, Viewer, concerns_viewer, names_hidden_from
from app.infrastructure.db.tables import (
    BankDocument,
    Case,
    CaseAccount,
    CaseBank,
    FreezeRecord,
    LlmCall,
    Message,
    MoneyHop,
    Run,
)

# A freeze in one of these states holds money right now.
HOLDING = ("STARTING", "ACTIVE", "UNDER_REVIEW")
MAX_FREEZES = 300
SEARCH_HITS = 20
SNIPPET_BEFORE, SNIPPET_LENGTH = 40, 160


@dataclass(frozen=True, slots=True)
class CaseFilter:
    """What the user chose above the list of cases. None means: no filter."""

    status: str | None = None
    attention: str | None = None  # "urgent" or "unsure"
    outcome: str | None = None
    bank: str | None = None
    text: str | None = None


def is_unsure() -> ColumnElement[bool]:
    """SQL condition: the case holds at least one sentence about what we don't know."""
    return Case.unsure[0].is_not(None)


# --- Cases ------------------------------------------------------------------------------


async def find_cases(
    session: AsyncSession,
    viewer: Viewer,
    wanted: CaseFilter,
    cursor: str | None = None,
    limit: int = PAGE_SIZE,
) -> CasePage:
    """One page of cases, newest first."""
    exact = _visible_match(viewer, wanted.text) if wanted.text else true()
    statement = (
        select(Case, Run.city_run_id, exact)
        .join(Run, Run.id == Case.run_id)
        .options(
            load_only(
                *(getattr(Case, name) for name in _ROW_COLUMNS),
                Case.unsure,
                Case.victim_account,
                Case.created_at,
                raiseload=True,
            )
        )
        .where(concerns_viewer(viewer, Case.id), *_conditions(wanted, exact))
        .order_by(Case.created_at.desc(), Case.id.desc())
        .limit(limit + 1)
    )
    if cursor:
        statement = statement.where(
            tuple_(Case.created_at, Case.id) < tuple_(*decode_case_cursor(cursor))
        )
    found = (await session.execute(statement)).all()
    page = found[:limit]
    rows = await case_rows(session, viewer, [(case, run) for case, run, _ in page])
    if wanted.text:
        # A title can also match in a part this viewer doesn't see, such as another bank's
        # account id. Showing that row would confirm a guess, so check the cleaned title.
        needle = wanted.text.lower()
        rows = [
            row
            for row, (_, _, is_exact) in zip(rows, page, strict=True)
            if is_exact or needle in row.title.lower()
        ]
    last = page[-1][0] if len(found) > limit else None
    return CasePage(
        items=rows, next=encode_cursor(last.created_at.isoformat(), last.id) if last else None
    )


_ROW_COLUMNS = (
    "id",
    "city_case_id",
    "kind",
    "title",
    "status",
    "outcome",
    "band",
    "score",
    "urgent",
    "stolen_amount",
    "frozen_amount",
    "cashed_out_amount",
    "opened_at",
    "closed_at",
)


def _conditions(wanted: CaseFilter, exact: ColumnElement[bool]) -> list[ColumnElement[bool]]:
    """Translate the chosen filters into SQL conditions."""
    conditions = []
    if wanted.status:
        conditions.append(Case.status == wanted.status)
    if wanted.attention == "urgent":
        conditions.append(Case.urgent)
    if wanted.attention == "unsure":
        conditions.append(is_unsure())
    if wanted.outcome:
        conditions.append(Case.outcome == wanted.outcome)
    if wanted.bank:
        conditions.append(
            select(CaseBank.case_id)
            .where(CaseBank.case_id == Case.id, CaseBank.bank == wanted.bank)
            .exists()
        )
    if wanted.text:
        conditions.append(or_(exact, Case.title.icontains(wanted.text, autoescape=True)))
    return conditions


def _visible_match(viewer: Viewer, text: str) -> ColumnElement[bool]:
    """Matches in something this viewer sees as it is: ids, references, own accounts."""
    return or_(
        func.coalesce(Case.city_case_id.icontains(text, autoescape=True), false()),
        func.lower(Run.city_run_id) == text.strip().lower(),  # exact: R-1 is not R-10
        func.coalesce(Case.disputed_transfer.icontains(text, autoescape=True), false()),
        select(CaseAccount.case_id)
        .where(CaseAccount.case_id == Case.id, _account_matches(viewer, text))
        .exists(),
        select(MoneyHop.case_id)
        .where(MoneyHop.case_id == Case.id, MoneyHop.transfer_ref.icontains(text, autoescape=True))
        .exists(),
    )


def _account_matches(viewer: Viewer, text: str) -> ColumnElement[bool]:
    """SQL condition for a matching account id. A bank only matches its own accounts."""
    matches = CaseAccount.account_id.icontains(text, autoescape=True)
    return matches if viewer.is_admin else and_(CaseAccount.bank == viewer.bank, matches)


async def case_rows(
    session: AsyncSession, viewer: Viewer, cases: Sequence[tuple[Case, str]]
) -> list[CaseRow]:
    """Turn cases into list rows, adding what other tables know about them."""
    ids = [case.id for case, _ in cases]
    if not ids:
        return []
    banks = await banks_of(session, ids)
    costs = await _costs_of(session, ids)
    names = await hidden_names(session, viewer, ids)
    rows = []
    for case, run in cases:
        values = {name: getattr(case, name) for name in _ROW_COLUMNS}
        values["title"] = Redactor(viewer, names[case.id]).text(case.title)
        rows.append(
            CaseRow(
                **values,
                run=run,
                unsure_count=len(case.unsure or []),
                banks=sorted(banks[case.id]),
                caller_bank=caller_bank(case, banks[case.id]),
                llm_cost_usd=costs.get(case.id, 0.0),
            )
        )
    return rows


def caller_bank(case: Case, banks: dict[str, str]) -> str | None:
    """The bank of the customer who reported the case. With several, the victim's own bank."""
    callers = sorted(bank for bank, why in banks.items() if why == "CALLER")
    victims_bank = BANK_BY_PREFIX.get((case.victim_account or "")[:2])
    return victims_bank if victims_bank in callers else next(iter(callers), None)


async def banks_of(
    session: AsyncSession, case_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, dict[str, str]]:
    """For each case: bank -> why it concerns that bank (CALLER or ACCOUNT)."""
    banks: dict[uuid.UUID, dict[str, str]] = defaultdict(dict)
    for row in await session.scalars(select(CaseBank).where(CaseBank.case_id.in_(case_ids))):
        banks[row.case_id][row.bank] = row.why
    return banks


async def _costs_of(
    session: AsyncSession, case_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, float]:
    """What the language models cost for each case, as one number in US dollars."""
    found = await session.execute(
        select(LlmCall.case_id, func.sum(LlmCall.cost_usd))
        .where(LlmCall.case_id.in_(case_ids))
        .group_by(LlmCall.case_id)
    )
    return {case_id: float(cost) for case_id, cost in found}


async def hidden_names(
    session: AsyncSession, viewer: Viewer, case_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, ...]]:
    """For each case, the people whose names this viewer may not read.

    These are the callers, the owners of accounts in the case as far as they ever wrote to
    us, and the people a hidden caller mentioned, such as a father whose money was stolen.
    """
    names: dict[uuid.UUID, tuple[str, ...]] = defaultdict(tuple)
    if not case_ids:
        return names
    callers = select(Message.case_id, Message.customer_name).where(
        Message.case_id.in_(case_ids), names_hidden_from(viewer)
    )
    with_hidden_caller = set()
    for case_id, name in await session.execute(callers.distinct()):
        with_hidden_caller.add(case_id)
        names[case_id] += (name,)

    owners = (
        select(CaseAccount.case_id, Message.customer_name)
        .join(
            Message,
            and_(
                Message.run_id == CaseAccount.run_id,
                Message.bank == CaseAccount.bank,
                Message.customer_accounts.has_key(CaseAccount.account_id),
            ),
        )
        .where(CaseAccount.case_id.in_(case_ids), names_hidden_from(viewer))
    )
    for case_id, name in await session.execute(owners.distinct()):
        names[case_id] += (name,)

    if with_hidden_caller:
        mentioned = select(Case.id, Case.state["people"]).where(Case.id.in_(with_hidden_caller))
        for case_id, people in await session.execute(mentioned):
            names[case_id] += tuple(str(person) for person in people or [])
    return names


# --- Freezes ----------------------------------------------------------------------------


def freezes_with_titles() -> Select[Any]:
    """Freezes with the title of the document that allowed them, from this run or the library."""
    title = (
        select(BankDocument.title)
        .where(
            BankDocument.document_id == FreezeRecord.basis,
            or_(BankDocument.run_id.is_(None), BankDocument.run_id == FreezeRecord.run_id),
        )
        .order_by(BankDocument.run_id.nulls_last())
        .limit(1)
        .scalar_subquery()
    )
    return select(FreezeRecord, title)


async def find_freezes(
    session: AsyncSession, viewer: Viewer, status: str | None
) -> list[FreezeRow]:
    """The bank's own freezes, newest first."""
    statement = (
        freezes_with_titles()
        .where(FreezeRecord.bank == viewer.bank, concerns_viewer(viewer, FreezeRecord.case_id))
        .order_by(FreezeRecord.updated_at.desc(), FreezeRecord.freeze_id.desc())
        .limit(MAX_FREEZES)
    )
    if status:
        statement = statement.where(FreezeRecord.status == status)
    redactor = Redactor(viewer)
    return [freeze_row(redactor, *row) for row in await session.execute(statement)]


def freeze_row(redactor: Redactor, freeze: FreezeRecord, basis_title: str | None) -> FreezeRow:
    """One freeze as a list shows it, with another bank's account id shortened."""
    return FreezeRow(
        freeze_id=freeze.freeze_id,
        case_id=freeze.case_id,
        account_id=redactor.account(freeze.account_id, freeze.bank),
        bank=freeze.bank,
        amount=freeze.amount,
        kind=freeze.kind,
        status=freeze.status,
        basis=freeze.basis,
        basis_title=basis_title,
        # A freeze rests on a rule of the bank that holds it. The admin panel has no library.
        basis_can_open=not redactor.viewer.is_admin and redactor.viewer.owns(freeze.bank),
        created_at=freeze.created_at,
        expires_at=freeze.expires_at,
    )


# --- Search -----------------------------------------------------------------------------


async def find_accounts(session: AsyncSession, viewer: Viewer, text: str) -> list[AccountHit]:
    """Accounts that appear in cases. A bank can only look up its own: a search that
    answered for others would let an officer test which accounts are in trouble elsewhere."""
    found = await session.execute(
        select(CaseAccount.account_id, CaseAccount.bank, func.count())
        .where(_account_matches(viewer, text), concerns_viewer(viewer, CaseAccount.case_id))
        .group_by(CaseAccount.account_id, CaseAccount.bank)
        .order_by(func.count().desc(), CaseAccount.account_id)
        .limit(SEARCH_HITS)
    )
    return [AccountHit(account_id=a, bank=b, cases=n) for a, b, n in found]


async def find_messages(session: AsyncSession, viewer: Viewer, text: str) -> list[MessageHit]:
    """Messages of the bank's own customers. The admin may not read any, so finds none."""
    if viewer.is_admin:
        return []
    found = await session.scalars(
        select(Message)
        .where(
            Message.bank == viewer.bank,
            or_(
                Message.text.icontains(text, autoescape=True),
                Message.transfer_ref.icontains(text, autoescape=True),
                Message.customer_name.icontains(text, autoescape=True),
                Message.city_message_id.icontains(text, autoescape=True),
            ),
        )
        .order_by(Message.at.desc())
        .limit(SEARCH_HITS)
    )
    return [MessageHit(case_id=m.case_id, snippet=_snippet(m.text, text), at=m.at) for m in found]


def _snippet(message: str, text: str) -> str:
    """The part of the message around the match."""
    start = max(0, message.lower().find(text.lower()) - SNIPPET_BEFORE)
    part = message[start : start + SNIPPET_LENGTH].strip()
    return f"{'…' if start else ''}{part}{'…' if start + SNIPPET_LENGTH < len(message) else ''}"
