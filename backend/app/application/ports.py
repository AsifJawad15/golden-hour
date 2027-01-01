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
    """The city accepted an action. Its result arrives at `ready_at`."""

    action_id: str
    ready_at: datetime  # city time


class City(Protocol):
    """Byte City's API. Look-ups return None when the city has no such thing (404)."""

    async def connect_bank(self, run: str, bank: str, token: str) -> None:
        """Send a bank's token back, which connects that bank for this run."""

    async def run_state(self, run: str) -> dict[str, Any]:
        """Where the run is: its clock, messages and our cases."""

    async def events_after(self, run: str, n: int) -> list[dict[str, Any]]:
        """Every event after number `n`, to catch up after a restart."""

    async def transfer(self, run: str, ref: str) -> Transfer | None:
        """One transfer: who sent it, who got it, how much and when."""

    async def account(self, run: str, account_id: str) -> Account | None:
        """One account: owner, balance, monthly totals and freezes."""

    async def account_transfers(
        self, run: str, account_id: str, since: datetime | None = None
    ) -> list[AccountTransfer]:
        """Transfers in and out of an account, newest first."""

    async def freeze(self, run: str, freeze_id: str) -> Freeze | None:
        """A freeze as it is now."""

    async def file(self, run: str, file_id: str) -> bytes:
        """The bytes of a PDF that a caller sent."""

    async def download(self, run: str, url: str) -> bytes:
        """The bytes behind an attachment's own address inside the city's API."""

    async def reply(self, run: str, message_id: str, text: str) -> None:
        """Answer a customer's message without opening a case."""

    async def open_case(self, run: str, message_ids: list[str]) -> str:
        """Open a case for these messages and return its id. Safe to repeat."""

    async def add_message(self, run: str, case_id: str, message_id: str) -> None:
        """Add another message about the same matter to a case."""

    async def start_action(
        self, run: str, case_id: str, action: dict[str, Any], idempotency_key: str
    ) -> StartedAction:
        """Ask a bank or a caller to do something. The key makes a repeat harmless."""

    async def action(self, run: str, action_id: str) -> dict[str, Any] | None:
        """An action and its result, or None when the city doesn't know it."""

    async def close_case(
        self,
        run: str,
        case_id: str,
        outcome: str,
        message_to_caller: str,
        report_to_bank: str,
        evidence: list[str],
    ) -> None:
        """Close a case with its outcome, a message and a report. This is final."""

    async def documents(self) -> list[dict[str, Any]]:
        """Every bank document of the library."""

    async def document_file(self, document_id: str) -> bytes:
        """The PDF of a bank document."""


# --- Language model --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CallContext:
    """Who pays for a model call, and how urgent it is."""

    run_id: uuid.UUID | None = None
    case_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None
    urgent: bool = False  # possible thefts go ahead of questions when calls are scarce
    patience: float | None = None  # seconds for all models together; None = the usual limit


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
    """A reply to a question, with the documents and notices it rests on."""

    text: str
    sources: tuple[str, ...]
    answered: bool  # False = the documents do not say; the text admits it


class Reader(Protocol):
    """Everything we ask a language model. Each method has a safe result when models fail."""

    @property
    def has_models(self) -> bool:
        """False when no model is set up at all, so waiting for one is pointless."""
        ...

    async def read_message(
        self, text: str, caller: Caller, transfer_ref: str | None, ctx: CallContext
    ) -> Claim:
        """Understand what a caller wrote: what they want, and which facts they name."""

    async def read_file(
        self, pdf: bytes, asked_for: CallerInfo | None, ctx: CallContext
    ) -> FileFacts:
        """Read a caller's PDF, which is often a scan or a photo."""

    async def judge_story(
        self, statements: list[str], records: list[str], ctx: CallContext
    ) -> StoryOpinion:
        """Compare a caller's story with facts from the records. A capped opinion only."""

    async def same_matter(self, report: str, known: list[str], ctx: CallContext) -> int | None:
        """Which of these known thefts is this report about? Its position, or None."""
        ...

    async def answer_question(
        self,
        question: str,
        language: Language,
        bank: Bank,
        today: datetime,
        passages: list[Passage],
        own_account_facts: list[str],
        ctx: CallContext,
    ) -> Answer:
        """Answer a question from the given passages and facts, and from nothing else."""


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

    async def apply_change(self, run_id: uuid.UUID, change: RuleChange, ctx: CallContext) -> Policy:
        """Read a document that arrived in the middle of a run and use it from now on."""

    async def passages(
        self, run_id: uuid.UUID, bank: Bank, question: str, on: datetime, limit: int = 6
    ) -> list[Passage]:
        """Best passages of documents in force at `bank` or city-wide, and the bank's notices."""
        ...
