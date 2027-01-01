"""One case in full, as one particular viewer may read it.

Loading and hiding happen in the same place on purpose: every text leaves through the
`Redactor`, so a new field can't be added here without deciding what it reveals.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.banks import bank_name
from app.api.documents import is_readable
from app.api.queries import (
    HOLDING,
    banks_of,
    case_rows,
    freeze_row,
    freezes_with_titles,
    hidden_names,
)
from app.api.schemas import (
    AccountView,
    CaseCost,
    CaseDetail,
    CorrectionUsed,
    CorrectionView,
    DocumentRef,
    LinkView,
    MapEdge,
    MapNode,
    MessageView,
    ModelCall,
    MoneyMap,
    ReasonView,
    StepView,
)
from app.api.visibility import (
    Redactor,
    Viewer,
    concerns_viewer,
    visibility_note,
    why_account_details_hidden,
    why_message_hidden,
    why_step_details_hidden,
)
from app.domain.models import CASH
from app.infrastructure.db.tables import (
    BankDocument,
    Case,
    CaseAccount,
    CaseLink,
    CaseStep,
    Correction,
    Evidence,
    FreezeRecord,
    LlmCall,
    Message,
    MoneyHop,
    Run,
    User,
)

# Far above what a real case has. They only protect the server from a runaway one.
MAX_STEPS = 1000
MAX_ROWS = 300

_ROLE_ORDER = {"VICTIM": 0, "SUSPECT": 1, "INNOCENT": 2}


@dataclass(frozen=True, slots=True)
class _Reading:
    """Everything needed to show one case to one viewer."""

    viewer: Viewer
    redactor: Redactor
    case: Case
    banks: dict[str, str]
    messages: Sequence[Message]
    caller_banks: frozenset[str]


async def visible_case(
    session: AsyncSession, viewer: Viewer, case_id: uuid.UUID
) -> tuple[Case, str] | None:
    """The case and its run's name, or None when it does not exist for this viewer."""
    found = await session.execute(
        select(Case, Run.city_run_id)
        .join(Run, Run.id == Case.run_id)
        .where(Case.id == case_id, concerns_viewer(viewer, Case.id))
    )
    row = found.first()
    return (row[0], row[1]) if row else None


async def read_case(session: AsyncSession, viewer: Viewer, case_id: uuid.UUID) -> CaseDetail | None:
    """Build the whole page of one case, or None when it is not for this viewer.

    The cost of the language models appears twice on purpose: `llm_cost_usd` is the one number
    for the case, the same as in the list, and `llm` adds the single calls behind it.
    """
    found = await visible_case(session, viewer, case_id)
    if found is None:
        return None
    case, run = found
    reading = await _open(session, viewer, case)
    clean = reading.redactor

    accounts = await _rows(session, CaseAccount, case.id, CaseAccount.account_id)
    freezes = await _freezes(session, reading)
    row = (await case_rows(session, viewer, [(case, run)]))[0]
    is_callers_bank = viewer.bank in reading.caller_banks
    return CaseDetail(
        **row.model_dump(),
        summary=clean.text(case.summary),
        unsure=clean.texts(case.unsure or []),
        held_for_now=held_for_now(case, accounts, [freeze for freeze, _ in freezes]),
        message_to_caller=clean.optional(case.message_to_caller) if is_callers_bank else None,
        report_to_bank=clean.optional(case.report_to_bank),
        visibility_note=visibility_note(viewer, reading.banks, reading.caller_banks),
        messages=[_message(reading, message) for message in reading.messages],
        steps=await _steps(session, reading),
        accounts=_accounts(reading, accounts),
        money_map=await _money_map(session, reading, accounts, freezes),
        freezes=[freeze_row(clean, freeze, title) for freeze, title in freezes],
        links=await _links(session, reading),
        corrections=await _corrections(session, reading),
        corrections_used=await _corrections_used(session, reading),
        llm=await _cost(session, case.id, row.llm_cost_usd),
    )


def held_for_now(
    case: Case, accounts: Sequence[CaseAccount], freezes: Sequence[FreezeRecord]
) -> int:
    """Stolen money that only a temporary freeze, or one under review, holds.

    Counted account by account, like `closing.secured`: money may have left before the freeze
    came, and then a freeze is larger than the stolen money it holds.
    """
    total = 0
    for account in accounts:
        mine = [f for f in freezes if f.account_id == account.account_id and f.status in HOLDING]
        for_good = sum(f.amount for f in mine if f.kind == "PERMANENT" and f.status == "ACTIVE")
        held = min(sum(f.amount for f in mine), account.stolen_resting)
        total += held - min(for_good, account.stolen_resting)
    return min(total, case.frozen_amount)


async def _open(session: AsyncSession, viewer: Viewer, case: Case) -> _Reading:
    """Collect whose names and words to hide before showing anything."""
    messages = await _rows(session, Message, case.id, Message.at)
    hidden = [m for m in messages if why_message_hidden(viewer, m.bank)]
    answers = await _hidden_answers(session, case.id, hidden)
    quotes = [m.text for m in hidden] + [answer.text for answer in answers]
    claims = [m.claim for m in hidden] + [answer.facts.get("claim") for answer in answers]
    sentences = [str(claim["summary"]) for claim in claims if claim and claim.get("summary")]
    sentences += await _foreign_reasons(session, viewer, case.id)
    banks = (await banks_of(session, [case.id]))[case.id]
    names = (await hidden_names(session, viewer, [case.id]))[case.id]
    return _Reading(
        viewer=viewer,
        redactor=Redactor(
            viewer,
            names=names,
            quotes=tuple(dict.fromkeys(quotes)),
            sentences=tuple(dict.fromkeys(sentences)),
        ),
        case=case,
        banks=banks,
        messages=messages,
        caller_banks=frozenset(
            {m.bank for m in messages} | {bank for bank, why in banks.items() if why == "CALLER"}
        ),
    )


async def _hidden_answers(
    session: AsyncSession, case_id: uuid.UUID, hidden: list[Message]
) -> list[Evidence]:
    """Answers and files from callers whose words this viewer may not read.

    An answer remembers the message it belongs to. One that doesn't is hidden to be safe.
    """
    if not hidden:
        return []
    authors = {m.city_message_id for m in hidden}
    answers = await session.scalars(
        select(Evidence).where(
            Evidence.case_id == case_id, Evidence.kind.in_(("STATEMENT", "FILE"))
        )
    )
    return [a for a in answers if a.facts.get("message_id", None) in {*authors, None}]


async def _foreign_reasons(session: AsyncSession, viewer: Viewer, case_id: uuid.UUID) -> list[str]:
    """Reasons about another bank's account. They reveal its history, also inside a report."""
    if viewer.is_admin:
        return []
    rows = await session.execute(
        select(CaseAccount.bank, CaseAccount.reasons).where(CaseAccount.case_id == case_id)
    )
    return [
        str(reason["text"]).rstrip(".")
        for bank, reasons in rows
        if not viewer.owns(bank)
        for reason in reasons
    ]


async def _rows(session: AsyncSession, table: Any, case_id: uuid.UUID, order: Any) -> list[Any]:
    """The rows of one table that belong to a case, in order."""
    found = await session.scalars(
        select(table).where(table.case_id == case_id).order_by(order).limit(MAX_ROWS)
    )
    return list(found)


# --- Messages and steps -----------------------------------------------------------------


def _message(reading: _Reading, message: Message) -> MessageView:
    """One message: in full for its own bank, otherwise with the reason why it is hidden."""
    hidden = why_message_hidden(reading.viewer, message.bank)
    claim = message.claim or {}
    return MessageView(
        id=message.city_message_id,
        bank=message.bank,
        customer_name=None if hidden else message.customer_name,
        text=None if hidden else message.text,
        hidden_reason=hidden,
        language=claim.get("language"),
        # The summary retells the message, and a file's name often names its owner.
        claim_summary=None if hidden else claim.get("summary"),
        files=[] if hidden else [_file_name(file) for file in message.attachments or []],
        at=message.at,
    )


def _file_name(file: Any) -> str:
    """The name of an attachment. Older records may hold just the name as text."""
    return str(file.get("name") or file.get("id")) if isinstance(file, dict) else str(file)


async def _steps(session: AsyncSession, reading: _Reading) -> list[StepView]:
    """Every step of the case in the order it happened, with the titles of its documents."""
    steps = list(
        await session.scalars(
            select(CaseStep)
            .where(CaseStep.case_id == reading.case.id)
            .order_by(CaseStep.id)
            .limit(MAX_STEPS)
        )
    )
    documents = await _documents(
        session, reading, {str(d) for step in steps for d in step.documents}
    )
    return [_step(reading, step, documents) for step in steps]


def _step(reading: _Reading, step: CaseStep, documents: dict[str, DocumentRef]) -> StepView:
    """One step, cleaned for the viewer. What was done stays visible, private details don't."""
    clean = reading.redactor
    bank = step.bank
    if step.kind == "MESSAGE" and bank is None:
        bank = next(iter(sorted(reading.caller_banks - {reading.viewer.bank})), None)
    hidden = why_step_details_hidden(reading.viewer, step.kind, bank)
    return StepView(
        id=step.id,
        kind=step.kind,
        title=clean.text(step.title),
        detail=hidden or clean.text(step.detail),
        reason="" if hidden else clean.text(step.reason),
        result=clean.text(step.result),
        status=step.status,
        bank=step.bank,
        documents=[
            documents.get(str(d), DocumentRef(id=str(d), title=str(d))) for d in step.documents
        ],
        evidence=clean.texts(step.evidence),
        unsure=[] if hidden else clean.texts(step.unsure),
        city_at=step.city_at,
        recorded_at=step.recorded_at,
    )


async def _documents(
    session: AsyncSession, reading: _Reading, document_ids: Iterable[str]
) -> dict[str, DocumentRef]:
    """The documents with their titles, so an officer doesn't have to know the ids by heart."""
    found = await session.execute(
        select(BankDocument.document_id, BankDocument.title, is_readable(reading.viewer))
        .where(
            BankDocument.document_id.in_(list(document_ids)),
            or_(BankDocument.run_id.is_(None), BankDocument.run_id == reading.case.run_id),
        )
        .order_by(BankDocument.run_id.nulls_first())  # the run's own version wins
    )
    # The admin panel has no library, so nothing can be opened from there.
    may_open = not reading.viewer.is_admin
    return {
        document_id: DocumentRef(id=document_id, title=title, can_open=may_open and readable)
        for document_id, title, readable in found
    }


# --- Accounts and the money map -----------------------------------------------------------


def _accounts(reading: _Reading, accounts: Sequence[CaseAccount]) -> list[AccountView]:
    """The judged accounts: the victim first, then suspects by the stolen money they hold."""
    ordered = sorted(accounts, key=lambda a: (_ROLE_ORDER.get(a.role, 9), -a.stolen_resting))
    return [
        AccountView(
            account_id=reading.redactor.account(account.account_id, account.bank),
            bank=account.bank,
            role=account.role,
            band=account.band,
            score=account.score,
            stolen_resting=account.stolen_resting,
            reasons=[_reason(reading, account.bank, reason) for reason in account.reasons or []],
        )
        for account in ordered
    ]


def _reason(reading: _Reading, bank: str, reason: dict[str, Any]) -> ReasonView:
    """Another bank sees which sign counted and how much, not what its customer did."""
    hidden = why_account_details_hidden(reading.viewer, bank)
    return ReasonView(
        code=str(reason.get("code", "")),
        points=int(reason.get("points", 0)),
        text=hidden or reading.redactor.text(str(reason.get("text", ""))),
    )


async def _money_map(
    session: AsyncSession,
    reading: _Reading,
    accounts: Sequence[CaseAccount],
    freezes: Sequence[tuple[FreezeRecord, str | None]],
) -> MoneyMap:
    """Accounts as nodes, transfers as edges. Nodes get neutral ids, because two shortened
    account numbers can look the same and the full one must not reach another bank."""
    hops = list(
        await session.scalars(
            select(MoneyHop)
            .where(MoneyHop.case_id == reading.case.id)
            .order_by(MoneyHop.depth, MoneyHop.at, MoneyHop.transfer_ref)
            .limit(MAX_ROWS)
        )
    )
    known = {account.account_id: account for account in accounts}
    frozen: dict[str, int] = {}
    for freeze, _ in freezes:
        if freeze.status in HOLDING:
            frozen[freeze.account_id] = frozen.get(freeze.account_id, 0) + freeze.amount

    nodes: dict[tuple[str, str], MapNode] = {}

    def node_id(account_id: str, bank: str) -> str:
        """The map's own id for an account. Creates its node when it appears first."""
        key = (account_id, bank)
        if key not in nodes:
            account = known.get(account_id)
            is_cash = account_id == CASH
            nodes[key] = MapNode(
                id=f"n{len(nodes) + 1}",
                label="Cash" if is_cash else reading.redactor.account(account_id, bank),
                bank=bank,
                role=account.role if account else CASH if is_cash else "OTHER",
                resting=account.stolen_resting if account else 0,
                frozen=frozen.get(account_id, 0),
            )
        return nodes[key].id

    edges = [
        MapEdge(
            id=hop.transfer_ref,
            source=node_id(hop.from_account, hop.from_bank),
            target=node_id(hop.to_account, hop.to_bank),
            amount=hop.amount,
            stolen_amount=hop.stolen_amount,
            at=hop.at,
        )
        for hop in hops
    ]
    return MoneyMap(nodes=list(nodes.values()), edges=edges)


async def _freezes(
    session: AsyncSession, reading: _Reading
) -> list[tuple[FreezeRecord, str | None]]:
    """All freezes of the case, at every bank, with the title of the document behind each."""
    found = await session.execute(
        freezes_with_titles()
        .where(FreezeRecord.case_id == reading.case.id)
        .order_by(FreezeRecord.created_at, FreezeRecord.freeze_id)
        .limit(MAX_ROWS)
    )
    return [(freeze, title) for freeze, title in found]


# --- Links, corrections, cost ---------------------------------------------------------------


async def _links(session: AsyncSession, reading: _Reading) -> list[LinkView]:
    """Other cases with the same suspect account. One that doesn't concern the viewer is
    still counted, because "this account did it before" matters, but nothing else is said."""
    found = (
        await session.execute(
            select(CaseLink, Case.title, concerns_viewer(reading.viewer, Case.id))
            .join(Case, Case.id == CaseLink.linked_case_id)
            .where(CaseLink.case_id == reading.case.id)
            .order_by(Case.opened_at, Case.id)
            .limit(MAX_ROWS)
        )
    ).all()
    visible_ids = [link.linked_case_id for link, _, visible in found if visible]
    names = await hidden_names(session, reading.viewer, visible_ids)
    return [
        LinkView(
            case_id=link.linked_case_id if visible else None,
            title=Redactor(reading.viewer, names[link.linked_case_id]).text(title)
            if visible
            else "A case that does not concern your bank",
            account_id=reading.redactor.text(link.account_id),
            visible=visible,
        )
        for link, title, visible in found
    ]


async def _corrections(session: AsyncSession, reading: _Reading) -> list[CorrectionView]:
    """What officers said was decided wrongly in this case."""
    found = await session.execute(
        select(Correction, User.name)
        .join(User, User.id == Correction.created_by)
        .where(Correction.case_id == reading.case.id)
        .order_by(Correction.created_at)
        .limit(MAX_ROWS)
    )
    return [correction_view(reading.viewer, reading.redactor, c, name) for c, name in found]


def correction_view(
    viewer: Viewer, redactor: Redactor, correction: Correction, author: str
) -> CorrectionView:
    """One correction. Another bank learns that an officer wrote it, but not who."""
    shows_author = viewer.is_admin or viewer.owns(correction.bank)
    return CorrectionView(
        id=correction.id,
        account_id=redactor.optional(correction.account_id),
        verdict=correction.verdict,
        reason=redactor.text(correction.reason),
        by=author if shows_author else f"An officer at {bank_name(correction.bank)}",
        at=correction.created_at,
    )


async def _corrections_used(session: AsyncSession, reading: _Reading) -> list[CorrectionUsed]:
    """Earlier corrections that changed this case. Each names the correction, or the case it
    was made on; the officer needs the case, if it is one they may open."""
    used = [
        u for u in (reading.case.state or {}).get("corrections_used", []) if isinstance(u, dict)
    ]
    sources = {source for u in used if (source := _as_uuid(u.get("from_case")))}
    if not sources:
        cases = {}
    else:
        found = await session.execute(
            select(Correction.id, Correction.case_id).where(Correction.id.in_(sources))
        )
        cases = {source: source for source in sources} | {c: case for c, case in found}
    visible = set(
        await session.scalars(
            select(Case.id).where(
                Case.id.in_(cases.values()), concerns_viewer(reading.viewer, Case.id)
            )
        )
    )
    names = await hidden_names(session, reading.viewer, set(cases.values()))
    views = []
    for u in used:
        case_id = cases.get(_as_uuid(u.get("from_case")))
        clean = Redactor(reading.viewer, names[case_id] + reading.redactor.names)
        views.append(
            CorrectionUsed(
                reason=clean.text(str(u.get("reason", ""))),
                verdict=str(u.get("verdict", "")),
                from_case=case_id if case_id in visible else None,
                effect=clean.text(str(u.get("effect", ""))),
            )
        )
    return views


def _as_uuid(value: Any) -> uuid.UUID | None:
    """The value as an id, or None if it isn't one."""
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def _cost(session: AsyncSession, case_id: uuid.UUID, total: float) -> CaseCost:
    """The case's model cost as one number, and the calls that add up to it."""
    calls = await _rows(session, LlmCall, case_id, LlmCall.id)
    return CaseCost(
        cost_usd=total,
        calls=[
            ModelCall(
                purpose=call.purpose,
                model=call.model,
                cost_usd=float(call.cost_usd),
                latency_ms=call.latency_ms,
                ok=call.ok,
                at=call.at,
            )
            for call in calls
        ],
    )
