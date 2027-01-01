"""The bank portal: what one bank's fraud officers can see and do.

No request here names a bank. The bank always comes from the signed-in officer, so there
is nothing to change in an address or a form to look at another bank's data.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import audit, notices
from app.api.case_detail import correction_view, read_case, visible_case
from app.api.dependencies import Db, Officer, SignedIn
from app.api.documents import find_documents, read_document
from app.api.errors import ApiError, not_found
from app.api.pagination import MAX_PAGE_SIZE, PAGE_SIZE
from app.api.queries import (
    HOLDING,
    SEARCH_HITS,
    CaseFilter,
    find_accounts,
    find_cases,
    find_freezes,
    find_messages,
    is_unsure,
)
from app.api.schemas import (
    AttentionFilter,
    CaseDetail,
    CasePage,
    CorrectionView,
    DocumentList,
    DocumentView,
    FreezeFilter,
    FreezeList,
    NewCorrection,
    NoticeInput,
    NoticeList,
    NoticeView,
    OutcomeFilter,
    PortalOverview,
    SafeText,
    SearchResult,
    StatusFilter,
)
from app.api.visibility import Redactor, Viewer, concerns_viewer
from app.infrastructure.db.tables import Case, CaseAccount, Correction, FreezeRecord
from app.observability.redaction import mask_phones

router = APIRouter(prefix="/portal", tags=["Bank portal"])

RECENT_CASES = 6
SearchText = Annotated[SafeText, Query(max_length=100)]
PageSize = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[str | None, Query(max_length=200)]


@router.get("/overview")
async def overview(officer: Officer, db: Db) -> PortalOverview:
    """The numbers at the top of the first page, and the newest cases."""
    viewer = officer.viewer
    async with db.transaction() as session:
        open_cases, urgent, unsure = (
            await session.execute(
                select(
                    func.count().filter(Case.status == "OPEN"),
                    func.count().filter(Case.urgent),
                    func.count().filter(is_unsure()),
                ).where(concerns_viewer(viewer, Case.id))
            )
        ).one()
        freezes, frozen = (
            await session.execute(
                select(func.count(), func.coalesce(func.sum(FreezeRecord.amount), 0)).where(
                    FreezeRecord.bank == viewer.bank, FreezeRecord.status.in_(HOLDING)
                )
            )
        ).one()
        recent = await find_cases(session, viewer, CaseFilter(), limit=RECENT_CASES)
    return PortalOverview(
        open_cases=open_cases,
        urgent_cases=urgent,
        unsure_cases=unsure,
        frozen_amount=frozen,
        active_freezes=freezes,
        recent=recent.items,
    )


# --- Cases ------------------------------------------------------------------------------


@router.get("/cases")
async def list_cases(
    officer: Officer,
    db: Db,
    status: StatusFilter = None,
    attention: AttentionFilter = None,
    outcome: OutcomeFilter = None,
    q: SearchText = "",
    cursor: Cursor = None,
    limit: PageSize = PAGE_SIZE,
) -> CasePage:
    """Cases that concern the bank, newest first, with filters and a search text."""
    wanted = CaseFilter(status, attention, outcome, text=q.strip() or None)
    async with db.transaction() as session:
        return await find_cases(session, officer.viewer, wanted, cursor, limit)


@router.get("/cases/{case_id}")
async def show_case(case_id: uuid.UUID, officer: Officer, db: Db) -> CaseDetail:
    """One case with every step, its reasons, documents, evidence and model cost."""
    async with db.transaction() as session:
        case = await read_case(session, officer.viewer, case_id)
    if case is None:
        raise not_found("case")
    return case


@router.post("/cases/{case_id}/corrections", status_code=201)
async def correct_case(
    case_id: uuid.UUID, form: NewCorrection, officer: Officer, db: Db
) -> CorrectionView:
    """Mark a decision as wrong and say why. Later cases with the same signs will use it."""
    viewer = officer.viewer
    async with db.transaction() as session:
        if await visible_case(session, viewer, case_id) is None:
            raise not_found("case")
        correction = Correction(
            case_id=case_id,
            bank=officer.bank,
            created_by=officer.user_id,
            account_id=form.account_id,
            verdict=form.verdict,
            reason=mask_phones(form.reason),
            signals=await _signals(session, viewer, case_id, form.account_id),
        )
        session.add(correction)
        await session.flush()
        audit.record(
            session,
            officer.email,
            "DECISION_CORRECTED",
            str(case_id),
            bank=officer.bank,
            verdict=form.verdict,
        )
    return correction_view(viewer, Redactor(viewer), correction, officer.name)


async def _signals(
    session: AsyncSession, viewer: Viewer, case_id: uuid.UUID, account_id: str | None
) -> list[str]:
    """The signs behind the corrected decision. Another bank's account is that bank's to judge,
    and the answer is the same whether or not it is part of the case."""
    judged = select(CaseAccount).where(CaseAccount.case_id == case_id)
    if account_id is None:
        judged = judged.where(CaseAccount.role != "VICTIM")
    else:
        judged = judged.where(CaseAccount.account_id == account_id, CaseAccount.bank == viewer.bank)
    accounts = list(await session.scalars(judged))
    if account_id is not None and not accounts:
        raise ApiError(
            422, "NOT_YOUR_ACCOUNT", "Choose an account of your own bank from this case."
        )
    if account_id is not None and all(account.role == "VICTIM" for account in accounts):
        # Nothing was judged about the account that lost the money. The officer means the case.
        return await _signals(session, viewer, case_id, None)
    if account_id is None:  # the officer speaks for the accounts of their own bank, if any
        accounts = [a for a in accounts if a.bank == viewer.bank] or accounts
    codes = [str(reason["code"]) for account in accounts for reason in account.reasons or []]
    return list(dict.fromkeys(codes))


@router.get("/freezes")
async def list_freezes(officer: Officer, db: Db, status: FreezeFilter = None) -> FreezeList:
    """Freezes on accounts of the officer's own bank."""
    async with db.transaction() as session:
        return FreezeList(items=await find_freezes(session, officer.viewer, status))


# --- Documents and notices ----------------------------------------------------------------


@router.get("/documents")
async def list_documents(officer: Officer, db: Db, q: SearchText = "") -> DocumentList:
    """Bank documents this officer can read, and whether each one counts today."""
    async with db.transaction() as session:
        return DocumentList(items=await find_documents(session, officer.viewer, q.strip()))


@router.get("/documents/{document_id}")
async def show_document(
    document_id: SafeText, officer: Officer, db: Db, case: uuid.UUID | None = None
) -> DocumentView:
    """One bank document with its text, as it counted for `case`. Nobody can change it here."""
    async with db.transaction() as session:
        document = await read_document(session, officer.viewer, document_id, case)
    if document is None:
        raise not_found("document")
    return document


@router.get("/notices")
async def list_notices(officer: Officer, db: Db) -> NoticeList:
    """The bank's own notices."""
    async with db.transaction() as session:
        return NoticeList(items=await notices.find_notices(session, officer.viewer))


@router.post("/notices", status_code=201)
async def add_notice(form: NoticeInput, officer: Officer, db: Db) -> NoticeView:
    """Write a new notice."""
    async with db.transaction() as session:
        return await notices.add_notice(session, officer, form)


@router.put("/notices/{notice_id}")
async def change_notice(
    notice_id: uuid.UUID, form: NoticeInput, officer: Officer, db: Db
) -> NoticeView:
    """Replace the text of a notice."""
    async with db.transaction() as session:
        return await notices.change_notice(session, officer, notice_id, form)


@router.delete("/notices/{notice_id}", status_code=204)
async def remove_notice(notice_id: uuid.UUID, officer: Officer, db: Db) -> Response:
    """Take a notice out of use."""
    async with db.transaction() as session:
        await notices.remove_notice(session, officer, notice_id)
    return Response(status_code=204)


# --- Search -----------------------------------------------------------------------------


@router.get("/search")
async def search(officer: Officer, db: Db, q: SearchText = "") -> SearchResult:
    """One search box over cases, accounts, messages, documents and notices."""
    async with db.transaction() as session:
        return await search_everything(session, officer, q)


async def search_everything(session: AsyncSession, user: SignedIn, q: str) -> SearchResult:
    """One box for everything. Used by the admin panel too, with the admin's view."""
    text, viewer = q.strip(), user.viewer
    if not text:
        return SearchResult(cases=[], accounts=[], messages=[], documents=[], notices=[])
    cases = await find_cases(session, viewer, CaseFilter(text=text), limit=SEARCH_HITS)
    return SearchResult(
        cases=cases.items,
        accounts=await find_accounts(session, viewer, text),
        messages=await find_messages(session, viewer, text),
        documents=await find_documents(session, viewer, text, limit=SEARCH_HITS),
        notices=await notices.find_notices(session, viewer, text, limit=SEARCH_HITS),
    )
