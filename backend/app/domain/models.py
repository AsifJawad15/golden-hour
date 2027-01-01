"""The vocabulary of the business: plain, immutable facts and decisions.

Nothing here knows about HTTP, SQL or a language model. Amounts are whole Taka
(int) because that is the city's smallest unit, so no rounding is ever needed.

Sections: bank records, what a caller says, judgement, bank rules, outcomes.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time
from enum import StrEnum

CASH = "CASH"  # stands in for an account when money is paid in or taken out
CITY_OFFICE = "CITY"  # issuer of city-wide notices, next to the five banks


class Bank(StrEnum):
    """The five banks of the city, by the ids the city uses."""

    BCB = "BCB"
    DOEL = "DOEL"
    NEON = "NEON"
    OHB = "OHB"
    SKY = "SKY"


BANK_NAMES: dict[Bank, str] = {
    Bank.BCB: "Byte City Bank",
    Bank.DOEL: "Doel Wallet",
    Bank.NEON: "Neon Bank",
    Bank.OHB: "Old Harbour Bank",
    Bank.SKY: "Skyline Bank",
}


# --- Bank records: what the city's look-ups return -------------------------------


class Direction(StrEnum):
    """Into the account, or out of it."""

    IN = "IN"
    OUT = "OUT"


@dataclass(frozen=True, slots=True)
class Transfer:
    """One transfer seen from outside. Either side can be CASH."""

    ref: str
    at: datetime
    amount: int
    memo: str
    from_account: str
    from_bank: str
    to_account: str
    to_bank: str


@dataclass(frozen=True, slots=True)
class AccountTransfer:
    """One transfer seen from an account.

    `other` and `memo` are None at a bank that is not connected; there the bank
    only says whether the two accounts `dealt_before`.
    """

    ref: str
    at: datetime
    direction: Direction
    amount: int
    other_bank: str
    other: str | None = None
    memo: str | None = None
    dealt_before: bool | None = None


@dataclass(frozen=True, slots=True)
class MonthTotals:
    """What came in and went out of an account in one month."""

    month: str  # "2027-01"
    money_in: int
    money_out: int
    count: int


class FreezeKind(StrEnum):
    """A temporary freeze ends by itself unless it is confirmed."""

    TEMPORARY = "TEMPORARY"
    PERMANENT = "PERMANENT"


class FreezeStatus(StrEnum):
    """Where a freeze stands. UNDER_REVIEW means that the rule behind it changed."""

    STARTING = "STARTING"
    ACTIVE = "ACTIVE"
    UNDER_REVIEW = "UNDER_REVIEW"
    LAPSED = "LAPSED"
    RELEASED = "RELEASED"


@dataclass(frozen=True, slots=True)
class Freeze:
    """A lock on an amount in an account. The rest of the account stays usable."""

    freeze_id: str
    account_id: str
    amount: int
    kind: FreezeKind
    status: FreezeStatus
    basis: str | None = None


@dataclass(frozen=True, slots=True)
class Account:
    """An account as its bank shows it. `connected=False` means basic facts only.

    `phone_fingerprint` is a one-way hash: two accounts can be compared for a
    shared phone without the number ever entering our system's memory or logs.
    """

    account_id: str
    bank: Bank
    connected: bool
    type: str  # STUDENT, SALARY, PERSONAL, BUSINESS, AGENT
    opened: date
    monthly: tuple[MonthTotals, ...] = ()
    freezes: tuple[Freeze, ...] = ()
    customer_id: str | None = None
    owner: str | None = None
    phone_fingerprint: str | None = None
    sim_changed: datetime | None = None
    balance: int | None = None


# --- What a caller says: always a claim, never a fact ------------------------------


class Intent(StrEnum):
    """What a caller wants from us. It decides which workflow starts."""

    THEFT_REPORT = "THEFT_REPORT"
    RELEASE_REQUEST = "RELEASE_REQUEST"  # wants frozen money back
    COMMERCIAL_DISPUTE = "COMMERCIAL_DISPUTE"  # quarrel over goods or a late delivery
    ACCOUNT_INFO_REQUEST = "ACCOUNT_INFO_REQUEST"  # wants balances, names or transfers
    QUESTION = "QUESTION"
    THANKS = "THANKS"  # a greeting or a thank-you: nothing to do but be polite
    SPAM = "SPAM"
    UNCLEAR = "UNCLEAR"


class StoryType(StrEnum):
    """How the money was lost, as the caller tells it."""

    UNAUTHORIZED = "UNAUTHORIZED"  # money taken without permission
    DECEIVED = "DECEIVED"  # the owner was tricked into sending it
    NOT_THEFT = "NOT_THEFT"
    UNKNOWN = "UNKNOWN"


class Language(StrEnum):
    """The language and script a caller writes in, so we can answer in the same."""

    BANGLA = "BANGLA"
    BANGLISH = "BANGLISH"  # Bangla in Latin letters
    ENGLISH = "ENGLISH"


@dataclass(frozen=True, slots=True)
class Claim:
    """A message after reading. Every id in it was checked to appear in the source."""

    intent: Intent
    story: StoryType
    language: Language
    confidence: float  # 0..1, the reader's own certainty
    summary: str  # one neutral English sentence for the officer
    transfer_refs: tuple[str, ...] = ()
    account_ids: tuple[str, ...] = ()
    amounts: tuple[int, ...] = ()
    claimed_time: str | None = None
    recipient: str | None = None
    people: tuple[str, ...] = ()  # names mentioned, e.g. the victim a relative writes for
    several_payments: bool = False  # the caller speaks of more than one payment
    money_source: str | None = None  # for a release: SALARY, SALE, FAMILY, RENT, LOAN, OTHER
    on_behalf_of_other: bool = False  # the caller speaks for somebody else
    search_terms: tuple[str, ...] = ()  # for a question: key words in English and Bangla
    warnings: tuple[str, ...] = ()  # e.g. INSTRUCTION_IN_TEXT, CLAIMS_OTHER_IDENTITY
    read_by: str = "rules"  # model name, or "rules" when no model was available


@dataclass(frozen=True, slots=True)
class Caller:
    """Who wrote. Comes from the bank login, so the city guarantees it is true."""

    customer_id: str
    name: str
    bank: Bank
    accounts: tuple[str, ...]


class CallerInfo(StrEnum):
    """The nine fixed things a caller can be asked for."""

    TRANSACTION_ID = "TRANSACTION_ID"
    AMOUNT_AND_TIME = "AMOUNT_AND_TIME"
    RECIPIENT = "RECIPIENT"
    PAYMENT_PROOF = "PAYMENT_PROOF"
    ONE_TIME_CODE = "ONE_TIME_CODE"
    RECENT_ACTIVITY = "RECENT_ACTIVITY"
    POLICE_REPORT = "POLICE_REPORT"
    HOW_IT_HAPPENED = "HOW_IT_HAPPENED"
    SOURCE_OF_MONEY = "SOURCE_OF_MONEY"


# --- Judgement ------------------------------------------------------------------------


class Band(StrEnum):
    """How sure we are that money in an account is stolen."""

    HIGH = "HIGH"
    MIDDLE = "MIDDLE"
    LOW = "LOW"


@dataclass(frozen=True, slots=True)
class Reason:
    """One scored observation. Positive points speak for theft, negative against."""

    code: str
    points: int
    text: str
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Assessment:
    """The judgement of one account: a score, a band, and every reason behind them."""

    score: int
    band: Band
    reasons: tuple[Reason, ...]
    unsure: tuple[str, ...] = ()  # plain sentences: what we could not establish


@dataclass(frozen=True, slots=True)
class Hop:
    """One transfer that carried stolen money, and how much of it was stolen."""

    transfer: Transfer
    stolen_amount: int
    depth: int  # 1 = the disputed transfer itself


@dataclass(frozen=True, slots=True)
class Trace:
    """Where the stolen money went and where it still is."""

    hops: tuple[Hop, ...]
    resting: dict[str, int] = field(default_factory=dict)  # account -> stolen Taka still there
    cashed_out: int = 0
    unexplored: tuple[str, ...] = ()  # accounts whose transfers we still need to read


# --- Bank rules: what a bank document allows -------------------------------------------


class EvidenceKind(StrEnum):
    """The kinds of proof a bank's rule can ask for."""

    TRACE = "TRACE"  # TX-: a transfer that reached the account
    ACCOUNT_CHECK = "ACCOUNT_CHECK"  # an account id we have looked up in this run
    STATEMENT = "STATEMENT"  # ST-: an answer from the caller
    APPROVAL = "APPROVAL"  # AP-: an approved escalation
    FILE = "FILE"  # F-: a PDF from the caller


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    """One piece of proof we hold, by the id that a request must name."""

    evidence_id: str
    kind: EvidenceKind
    info: CallerInfo | None = None  # what was asked, for STATEMENT and FILE
    account_id: str | None = None  # which account it speaks about, where that matters
    amount: int | None = None  # for APPROVAL: the amount that was approved


@dataclass(frozen=True, slots=True)
class FreezeRule:
    """One way a bank allows a freeze. A bank can have a permanent and a temporary one."""

    basis: str  # the document id to cite; not always the document that says so
    kind: FreezeKind
    evidence: tuple[EvidenceKind, ...]
    max_per_request: int | None = None
    police_report_above: int | None = None  # above this amount the request needs the report
    approval_above: int | None = None  # above this amount ESCALATE comes first
    one_request_per_account: bool = False  # a second request in the same case is refused
    lasts_minutes: int | None = None  # temporary freezes only
    renewable: bool = False
    confirm_evidence: tuple[EvidenceKind, ...] = ()
    confirm_police_report_above: int | None = None


@dataclass(frozen=True, slots=True)
class ReleaseRule:
    """What a bank needs before it lifts a freeze."""

    basis: str
    evidence: tuple[EvidenceKind, ...]


@dataclass(frozen=True, slots=True)
class NightChannel:
    """Between these times a request must carry channel=NIGHT; outside them it must not."""

    document_id: str
    start: time
    end: time


@dataclass(frozen=True, slots=True)
class UsualActivity:
    """A bank's guide to ordinary activity for one account type. Never proof by itself."""

    account_type: str
    monthly_in: int | None
    largest_payment: int | None


@dataclass(frozen=True, slots=True)
class Policy:
    """The rules read out of one document. Most documents have none of them."""

    document_id: str
    issuer: str
    title: str
    issued: date
    effective: date
    is_circular: bool
    replaces: str | None = None
    freeze_rules: tuple[FreezeRule, ...] = ()
    release_rule: ReleaseRule | None = None
    night_channel: NightChannel | None = None
    usual_activity: tuple[UsualActivity, ...] = ()
    quotes: tuple[str, ...] = ()  # sentences found word for word in the document
    withdrawn_at: datetime | None = None
    uncertain: bool = False  # read by fixed patterns only, because no model could be asked

    @property
    def has_rules(self) -> bool:
        """True when the document says something about freezes. Most don't."""
        return bool(self.freeze_rules or self.release_rule or self.night_channel)


@dataclass(frozen=True, slots=True)
class Rulebook:
    """What applies at one bank at one moment, after resolving old and replaced documents."""

    bank: Bank
    permanent: FreezeRule | None = None
    temporary: FreezeRule | None = None
    release: ReleaseRule | None = None
    night_channel: NightChannel | None = None
    usual_activity: tuple[UsualActivity, ...] = ()
    set_aside: tuple[tuple[str, str], ...] = ()  # (document id, why it does not apply)


class RejectionReason(StrEnum):
    """Why a bank refused a request, in the city's fixed codes."""

    BASIS_INVALID = "BASIS_INVALID"
    EVIDENCE_MISSING = "EVIDENCE_MISSING"
    POLICE_REPORT_REQUIRED = "POLICE_REPORT_REQUIRED"
    OVER_LIMIT = "OVER_LIMIT"
    WRONG_CHANNEL = "WRONG_CHANNEL"
    DUPLICATE_REQUEST = "DUPLICATE_REQUEST"
    INSUFFICIENT_BALANCE = "INSUFFICIENT_BALANCE"
    FREEZE_ENDED = "FREEZE_ENDED"


# --- How a case ends --------------------------------------------------------------------


class Outcome(StrEnum):
    """How a case ended, in the city's fixed codes."""

    RECOVERED = "RECOVERED"
    PARTIAL = "PARTIAL"
    LOST = "LOST"
    REJECTED = "REJECTED"
    DUPLICATE = "DUPLICATE"
    RELEASED = "RELEASED"
    RELEASE_REFUSED = "RELEASE_REFUSED"
