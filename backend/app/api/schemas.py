"""The JSON shapes of the portal API, as agreed in docs/contracts.md section 4.

City times keep the city's +06:00 offset, so an officer sees the hour the customer saw.
Our own times (when we recorded something) are UTC.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field
from pydantic import StringConstraints as Text

from app.api.banks import CITY_ZONE
from app.domain.models import Bank, Outcome


def _storable(value: str) -> str:
    """Postgres can't store this character. Refuse it here instead of failing there."""
    if "\x00" in value:
        raise ValueError("contains a character that can't be stored")
    return value


CityTime = Annotated[datetime, AfterValidator(lambda at: at.astimezone(CITY_ZONE))]
SafeText = Annotated[str, AfterValidator(_storable)]

# Spaces around a text are removed before its length is checked, so blanks count as empty.
PersonName = Annotated[
    str, Text(strip_whitespace=True, min_length=1, max_length=80), AfterValidator(_storable)
]
AccountId = Annotated[
    str, Text(strip_whitespace=True, min_length=1, max_length=40), AfterValidator(_storable)
]
Explanation = Annotated[
    str, Text(strip_whitespace=True, min_length=5, max_length=1000), AfterValidator(_storable)
]
NoticeTitle = Annotated[
    str, Text(strip_whitespace=True, min_length=1, max_length=120), AfterValidator(_storable)
]
NoticeBody = Annotated[
    str, Text(strip_whitespace=True, min_length=1, max_length=2000), AfterValidator(_storable)
]

Verdict = Literal["SHOULD_FREEZE", "SHOULD_NOT_FREEZE"]

# The screens send empty filters as `status=`; that means "no filter".
_NO_FILTER = BeforeValidator(lambda value: value or None)
StatusFilter = Annotated[Literal["OPEN", "CLOSED"] | None, _NO_FILTER]
AttentionFilter = Annotated[Literal["urgent", "unsure"] | None, _NO_FILTER]
OutcomeFilter = Annotated[Outcome | None, _NO_FILTER]
BankFilter = Annotated[Bank | None, _NO_FILTER]
FreezeFilter = Annotated[
    Literal["STARTING", "ACTIVE", "UNDER_REVIEW", "LAPSED", "RELEASED"] | None, _NO_FILTER
]


class Input(BaseModel):
    """A request body. Unknown fields are a mistake, so say so."""

    model_config = ConfigDict(extra="forbid")


# --- Sign-in ------------------------------------------------------------------------------


class SignUp(Input):
    """An officer asks for access to one bank's portal."""

    bank: Bank
    name: PersonName
    email: Annotated[
        str,
        Text(strip_whitespace=True, to_lower=True, max_length=254),
        Text(pattern=r"^[^@\s\x00]+@[^@\s\x00]+\.[^@\s\x00]+$"),
    ]
    password: Annotated[str, Field(min_length=10, max_length=128)]


class NewPassword(Input):
    """Change one's own password. The old one proves that it isn't just an open browser."""

    current: Annotated[str, Field(max_length=128)]
    new: Annotated[str, Field(min_length=10, max_length=128)]


class GivenPassword(BaseModel):
    """A new password for an officer who forgot theirs. Shown to the admin once, never stored."""

    password: str


class SignUpResult(BaseModel):
    """Every new account starts by waiting for an admin."""

    access: Literal["PENDING"] = "PENDING"


class LogIn(Input):
    """Email and password. Any text is accepted, so a wrong one gets the usual answer."""

    email: Annotated[
        str, Text(strip_whitespace=True, to_lower=True, max_length=254), AfterValidator(_storable)
    ]
    password: Annotated[str, Field(max_length=128)]


class Me(BaseModel):
    """The signed-in person."""

    id: uuid.UUID
    name: str
    email: str
    role: Literal["ADMIN", "OFFICER"]
    bank: str | None
    bank_name: str | None
    access: Literal["ACTIVE", "PENDING", "SUSPENDED"]


# --- Cases --------------------------------------------------------------------------------


class CaseRow(BaseModel):
    """One case in a list. `llm_cost_usd` is the whole model cost of the case, in one number."""

    id: uuid.UUID
    city_case_id: str | None
    run: str
    kind: str
    title: str
    status: str
    outcome: str | None
    band: str | None
    score: int | None
    urgent: bool
    unsure_count: int
    stolen_amount: int
    frozen_amount: int
    cashed_out_amount: int
    banks: list[str]
    caller_bank: str | None
    opened_at: CityTime
    closed_at: CityTime | None
    llm_cost_usd: float


class CasePage(BaseModel):
    """One page of cases. `next` is the cursor of the following page, or None at the end."""

    items: list[CaseRow]
    next: str | None


class MessageView(BaseModel):
    """A customer's message. Name and text are None when `hidden_reason` says why."""

    id: str
    bank: str
    customer_name: str | None
    text: str | None
    hidden_reason: str | None
    language: str | None
    claim_summary: str | None
    files: list[str]
    at: CityTime


class DocumentRef(BaseModel):
    """A bank document that a step relied on. Another bank's rules can't be opened."""

    id: str
    title: str
    can_open: bool = False


class StepView(BaseModel):
    """One step of a case: what happened, why, with what result, and what was unsure."""

    id: int
    kind: str
    title: str
    detail: str
    reason: str
    result: str
    status: str
    bank: str | None
    documents: list[DocumentRef]
    evidence: list[str]
    unsure: list[str]
    city_at: CityTime
    recorded_at: datetime


class ReasonView(BaseModel):
    """One sign that counted for (plus) or against (minus) a theft."""

    code: str
    points: int
    text: str


class AccountView(BaseModel):
    """What we concluded about one account."""

    account_id: str
    bank: str
    role: str
    band: str | None
    score: int | None
    stolen_resting: int
    reasons: list[ReasonView]


class MapNode(BaseModel):
    """An account, or cash, on the money map."""

    id: str  # only means something inside this map; two shortened labels can be the same
    label: str
    bank: str
    role: str
    resting: int
    frozen: int


class MapEdge(BaseModel):
    """One transfer on the money map. In JSON its ends are called `from` and `to`."""

    model_config = ConfigDict(serialize_by_alias=True)

    id: str
    source: str = Field(serialization_alias="from")
    target: str = Field(serialization_alias="to")
    amount: int
    stolen_amount: int
    at: CityTime


class MoneyMap(BaseModel):
    """Where the stolen money went, as a graph."""

    nodes: list[MapNode]
    edges: list[MapEdge]


class FreezeRow(BaseModel):
    """One freeze, with the document that allowed it."""

    freeze_id: str
    case_id: uuid.UUID
    account_id: str
    bank: str
    amount: int
    kind: str
    status: str
    basis: str | None
    basis_title: str | None
    basis_can_open: bool
    created_at: CityTime
    expires_at: CityTime | None


class FreezeList(BaseModel):
    """Freezes of one bank."""

    items: list[FreezeRow]


class LinkView(BaseModel):
    """Another case whose stolen money reached the same account."""

    case_id: uuid.UUID | None  # None when the other case is not for this viewer
    title: str
    account_id: str
    visible: bool


class CorrectionView(BaseModel):
    """An officer's remark that a decision was wrong."""

    id: uuid.UUID
    account_id: str | None
    verdict: str
    reason: str
    by: str
    at: datetime


class CorrectionUsed(BaseModel):
    """An earlier correction that changed the judgement of this case."""

    reason: str
    verdict: str
    from_case: uuid.UUID | None  # None when that case is not for this viewer
    effect: str


class ModelCall(BaseModel):
    """One call to a language model and what it cost."""

    purpose: str
    model: str
    cost_usd: float
    latency_ms: int
    ok: bool
    at: datetime


class CaseCost(BaseModel):
    """The model cost of a case: `cost_usd` is the total, `calls` shows what it consists of."""

    cost_usd: float
    calls: list[ModelCall]


class CaseDetail(CaseRow):
    """Everything on the page of one case. Starts with the same fields as its row in a list,
    so the cost of the case is `llm_cost_usd` here too, and equal to `llm.cost_usd`.
    """

    summary: str
    unsure: list[str]
    held_for_now: int  # the part of `frozen_amount` that a bank may still let go
    message_to_caller: str | None
    report_to_bank: str | None
    visibility_note: str
    messages: list[MessageView]
    steps: list[StepView]
    accounts: list[AccountView]
    money_map: MoneyMap
    freezes: list[FreezeRow]
    links: list[LinkView]
    corrections: list[CorrectionView]
    corrections_used: list[CorrectionUsed]
    llm: CaseCost


class NewCorrection(Input):
    """An officer marks a decision as wrong and says why."""

    account_id: AccountId | None = None  # None = the whole case
    verdict: Verdict
    reason: Explanation


# --- Bank portal --------------------------------------------------------------------------


class PortalOverview(BaseModel):
    """The first page of the bank portal."""

    open_cases: int
    urgent_cases: int
    unsure_cases: int
    frozen_amount: int
    active_freezes: int
    recent: list[CaseRow]


class DocumentRow(BaseModel):
    """A bank document, whether it counts today, and why."""

    document_id: str
    issuer: str
    title: str
    effective: date
    in_force: bool
    note: str


class DocumentList(BaseModel):
    """Bank documents without their texts."""

    items: list[DocumentRow]


class DocumentView(DocumentRow):
    """A bank document with its text."""

    body: str


class NoticeInput(Input):
    """What an officer types into a notice."""

    title: NoticeTitle
    body: NoticeBody


class NoticeView(BaseModel):
    """A bank's own notice."""

    id: uuid.UUID
    title: str
    body: str
    created_at: datetime
    updated_at: datetime
    by: str


class NoticeList(BaseModel):
    """The notices of a bank."""

    items: list[NoticeView]


class AccountHit(BaseModel):
    """An account found by the search, and in how many cases it appears."""

    account_id: str
    bank: str
    cases: int


class MessageHit(BaseModel):
    """A message found by the search: the part around the match."""

    case_id: uuid.UUID | None  # None for a question that never became a case
    snippet: str
    at: CityTime


class SearchResult(BaseModel):
    """Everything the search found, by kind."""

    cases: list[CaseRow]
    accounts: list[AccountHit]
    messages: list[MessageHit]
    documents: list[DocumentRow]
    notices: list[NoticeView]


# --- Admin panel --------------------------------------------------------------------------


class RunRow(BaseModel):
    """One run of the city and how much work it brought."""

    id: uuid.UUID
    run: str
    status: str
    starts_at: CityTime | None
    ends_at: CityTime | None
    seconds_per_minute: int | None
    connected_banks: list[str]
    messages: int
    cases: int
    open_cases: int
    frozen_amount: int  # stolen money that freezes of this run hold
    created_at: datetime


class Totals(BaseModel):
    """Numbers over all runs."""

    messages: int
    cases: int
    open_cases: int
    frozen_amount: int
    failures: int
    llm_cost_usd: float


class BankActivity(BaseModel):
    """How much one bank is concerned. Works for banks without a portal too."""

    bank: str
    name: str
    status: str
    cases: int
    frozen_amount: int


class AdminOverview(BaseModel):
    """The first page of the admin panel."""

    runs: list[RunRow]
    totals: Totals
    by_bank: list[BankActivity]


class OfficerRow(BaseModel):
    """One officer as the admin sees them."""

    id: uuid.UUID
    name: str
    email: str
    status: str
    created_at: datetime


class BankRow(BaseModel):
    """One bank, its portal status and its officers."""

    bank: str
    name: str
    status: str
    officers: list[OfficerRow]


class BankList(BaseModel):
    """All five banks."""

    items: list[BankRow]


class ActivityRow(BaseModel):
    """One recorded step of any case."""

    at: datetime
    run: str
    bank: str | None
    case_id: uuid.UUID
    title: str
    status: str


class ActivityPage(BaseModel):
    """One page of activity. `next` is the cursor of the following page."""

    items: list[ActivityRow]
    next: str | None


class FailureRow(BaseModel):
    """Something that failed. `resolved` says if a later try worked."""

    at: datetime
    run: str | None
    where: Literal["EVENT", "ACTION", "REFUSAL", "MODEL_CALL"]
    what: str
    attempts: int
    resolved: bool


class FailureList(BaseModel):
    """Failures, newest first."""

    items: list[FailureRow]


class ModelCost(BaseModel):
    """What one model cost over all calls."""

    model: str
    calls: int
    failed: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


class PurposeCost(BaseModel):
    """What one kind of task cost, such as reading messages."""

    purpose: str
    calls: int
    cost_usd: float


class CaseCostRow(BaseModel):
    """What the language models cost for one case, as one number."""

    case_id: uuid.UUID
    title: str
    calls: int
    cost_usd: float


class Costs(BaseModel):
    """The cost page. `shared_usd` is for calls that belong to no case, such as reading a rule."""

    total_usd: float
    calls: int
    by_model: list[ModelCost]
    by_purpose: list[PurposeCost]
    by_case: list[CaseCostRow]
    shared_usd: float
