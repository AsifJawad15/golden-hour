"""What the application needs from the outside world, as interfaces.

The workflow depends on these, never on HTTP or a vendor SDK. Tests swap in fakes.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from app.domain.models import (
    Account,
    AccountTransfer,
    Bank,
    Caller,
    CallerInfo,
    Claim,
    Freeze,
    Language,
    Policy,
    StoryType,
    Transfer,
)

# --- Byte City ------------------------------------------------------------------------


class CityError(Exception):
    """The city said no. `code` is its fixed error code, such as CASE_CLOSED."""

    def __init__(self, code: str, message: str = "", details: dict[str, Any] | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.details = details or {}


class BankUnavailable(CityError):
    """503: the bank is down and the request did not happen. Safe to send again."""


class BankTimeout(CityError):
    """504, or no answer at all: the request may or may not have worked."""


@dataclass(frozen=True, slots=True)
class StartedAction:
    action_id: str
    ready_at: datetime  # city time


class City(Protocol):
    """Byte City's API. Look-ups return None when the city has no such thing (404)."""

    async def connect_bank(self, run: str, bank: str, token: str) -> None: ...
    async def run_state(self, run: str) -> dict[str, Any]: ...
    async def events_after(self, run: str, n: int) -> list[dict[str, Any]]: ...

    async def transfer(self, run: str, ref: str) -> Transfer | None: ...
    async def account(self, run: str, account_id: str) -> Account | None: ...
    async def account_transfers(
        self, run: str, account_id: str, since: datetime | None = None
    ) -> list[AccountTransfer]: ...
    async def freeze(self, run: str, freeze_id: str) -> Freeze | None: ...
    async def file(self, run: str, file_id: str) -> bytes: ...

    async def reply(self, run: str, message_id: str, text: str) -> None: ...
    async def open_case(self, run: str, message_ids: list[str]) -> str: ...
    async def add_message(self, run: str, case_id: str, message_id: str) -> None: ...
    async def start_action(
        self, run: str, case_id: str, action: dict[str, Any], idempotency_key: str
    ) -> StartedAction: ...
    async def action(self, run: str, action_id: str) -> dict[str, Any] | None: ...
    async def close_case(
        self,
        run: str,
        case_id: str,
        outcome: str,
        message_to_caller: str,
        report_to_bank: str,
        evidence: list[str],
    ) -> None: ...

    async def documents(self) -> list[dict[str, Any]]: ...
    async def document_file(self, document_id: str) -> bytes: ...


# --- Language model --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CallContext:
    """Who pays for a model call, and how urgent it is."""

    run_id: uuid.UUID | None = None
    case_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None
    urgent: bool = False  # possible thefts go ahead of questions when calls are scarce


@dataclass(frozen=True, slots=True)
class FileFacts:
    """What a caller's PDF says. A claim, to be compared with the bank records."""

    kind: str  # RECEIPT | POLICE_REPORT | SMS | PAYSLIP | INVOICE | OTHER
    readable: bool
    summary: str
    transfer_refs: tuple[str, ...] = ()
    account_ids: tuple[str, ...] = ()
    amounts: tuple[int, ...] = ()
    dates: tuple[str, ...] = ()
    names: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    read_by: str = "none"


@dataclass(frozen=True, slots=True)
class StoryOpinion:
    """The model's view of a caller's story. Worth at most 15 points either way."""

    story: StoryType
    points: int  # -15..15, positive speaks for theft
    why: str
    unsure: tuple[str, ...] = ()
    judged_by: str = "none"


@dataclass(frozen=True, slots=True)
class Passage:
    """A piece of a document or a notice that may answer a question."""

    source_id: str  # document id, or "NOTICE-<uuid>"
    title: str
    text: str
    is_notice: bool = False


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    sources: tuple[str, ...]
    answered: bool  # False = the documents do not say; the text admits it


class Reader(Protocol):
    """Everything we ask a language model. Each method has a safe result when models fail."""

    async def read_message(
        self, text: str, caller: Caller, transfer_ref: str | None, ctx: CallContext
    ) -> Claim: ...
    async def read_file(
        self, pdf: bytes, asked_for: CallerInfo | None, ctx: CallContext
    ) -> FileFacts: ...
    async def judge_story(
        self, statements: list[str], records: list[str], ctx: CallContext
    ) -> StoryOpinion: ...
    async def answer_question(
        self,
        question: str,
        language: Language,
        bank: Bank,
        today: datetime,
        passages: list[Passage],
        own_account_facts: list[str],
        ctx: CallContext,
    ) -> Answer: ...


# --- Bank documents ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RuleChange:
    """A bank replaced a document in the middle of a run."""

    bank: Bank
    withdrawn: str
    document: dict[str, Any]
    at: datetime
    freezes_under_review: tuple[str, ...] = field(default=())


class RuleLibrary(Protocol):
    """Bank documents as rules (for freezes) and as text (for questions)."""

    async def policies(self, run_id: uuid.UUID) -> list[Policy]:
        """The library plus this run's changes, with `withdrawn_at` filled in."""
        ...

    async def apply_change(
        self, run_id: uuid.UUID, change: RuleChange, ctx: CallContext
    ) -> Policy: ...

    async def passages(
        self, run_id: uuid.UUID, bank: Bank, question: str, on: datetime, limit: int = 6
    ) -> list[Passage]:
        """Best passages of documents in force at `bank` or city-wide, and the bank's notices."""
        ...
