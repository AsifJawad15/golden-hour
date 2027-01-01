"""Who may see what. The only place that decides it; every answer of the API passes here.

One theft often crosses banks, so one case belongs to several of them. Three rules:

1. A bank sees a case only if the case concerns it: its customer wrote to us, or stolen
   money reached one of its accounts. The table `case_banks` records this while the case is
   worked on, and it is the only thing we look at. Any other case answers "not found",
   because even "you may not see this" would reveal that the case exists.

2. In a shared case a bank sees the whole path of the money, but another bank's part only
   as bank, amount and time. Why not hide that part completely? Then the officer could not
   tell where their customer's money went, or why a freeze was asked for. Why not show it
   completely? City Notice 2 says that seeing a record is no permission to pass it on.
   So we shorten the account number to its last two digits: enough for two officers on the
   phone to be sure they mean the same account, not enough to look somebody up. What we
   noted about that account (its age, its usual amounts) stays with its own bank, which
   sees only the kind of sign and its points. Customers' names and words never cross banks.

3. Our own admin sees every case, because we must be able to support all banks, but no
   customer names and no message texts: running the service does not need them.

Sentences in the record were written for the case as a whole, so they can contain account
ids, names and quotes anywhere. `Redactor` cleans every one of them for the reader. Nothing
is removed from the database: the same case simply reads differently for each bank.
"""

import re
import uuid
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import ColumnElement, select, true
from sqlalchemy.orm import InstrumentedAttribute

from app.api.banks import BANK_BY_PREFIX, BANK_NAMES, bank_name
from app.domain.models import CASH
from app.infrastructure.db.tables import CaseBank, Message

NAME_HIDDEN = "the customer"
WORDS_HIDDEN = "[the customer's words are hidden]"

# An account id as people write it: with a hyphen, a space or nothing, a long dash or Bangla
# digits. Without a hyphen it needs three digits, so that ordinary text stays untouched.
_ACCOUNT_ID = re.compile(
    rf"(?<![A-Za-z0-9])({'|'.join(BANK_BY_PREFIX)})"
    r"(?:-|[ _]?[\u2010-\u2015\u2212\-]?[ _]?(?=\d{3}))(\d+)",
    re.IGNORECASE,
)

# Words that can be part of a customer's name, above all a shop's, but identify nobody.
_ORDINARY_WORDS = frozenset(
    {"the", "and", "for", "shop", "store"}
    | {word.lower() for name in BANK_NAMES.values() for word in name.split()}
)

# A quote may have been cut short in the record. Its beginning is enough to recognise it.
_QUOTE_START = 24
_SHORTEST_QUOTE = 12

# What we learned about an account belongs to its bank. What we did about it is shared.
_STEPS_ABOUT_AN_ACCOUNT = frozenset({"LOOKUP", "ASSESSMENT"})


@dataclass(frozen=True, slots=True)
class Viewer:
    """Who is looking. Being admin is said explicitly: a missing bank alone shows nothing."""

    bank: str | None = None
    is_admin: bool = False

    def owns(self, bank: str | None) -> bool:
        """Whether this is the viewer's own bank. An admin owns nobody's customers."""
        return self.bank is not None and self.bank == bank


def portal_access(role: str, user_status: str, bank_status: str | None) -> str:
    """ACTIVE, PENDING or SUSPENDED. An officer needs their own approval and their bank's."""
    statuses = {user_status} if role == "ADMIN" else {user_status, bank_status}
    if "SUSPENDED" in statuses:
        return "SUSPENDED"
    return "ACTIVE" if statuses == {"APPROVED"} else "PENDING"


# --- Rule 1: which cases and messages ---------------------------------------------------


def concerns_viewer(
    viewer: Viewer, case_id: InstrumentedAttribute[uuid.UUID]
) -> ColumnElement[bool]:
    """SQL condition for the cases a viewer may know about. Part of every case query."""
    if viewer.is_admin:
        return true()
    return (
        select(CaseBank.case_id)
        .where(CaseBank.case_id == case_id, CaseBank.bank == viewer.bank)
        .exists()
    )


def names_hidden_from(viewer: Viewer) -> ColumnElement[bool]:
    """SQL condition for the messages whose sender this viewer may not identify."""
    return true() if viewer.is_admin else Message.bank != viewer.bank


# --- Rule 2: what is left of another bank's part ------------------------------------------


@dataclass(frozen=True, slots=True)
class Redactor:
    """Rewrites text for one viewer of one case.

    `names` and `quotes` are the customers' names and words this viewer may not read. Names
    can appear although our own code never writes them: a language model sums up a message or
    a file, and may say who filed the police report. So the server removes them here and
    doesn't rely on the prompt that forbids it.
    """

    viewer: Viewer
    names: tuple[str, ...] = ()
    quotes: tuple[str, ...] = ()
    # Our own sentences about hidden things: a retold message, a reason about an account. They
    # often begin alike ("The caller reports that..."), so only the whole sentence counts.
    sentences: tuple[str, ...] = ()

    def text(self, value: str) -> str:
        """Any sentence of the record, without what this viewer may not read."""
        for quote in self.quotes:
            value = _without_quote(value, quote)
        for sentence in self.sentences:
            value = value.replace(sentence, WORDS_HIDDEN)
        if people := _pattern_of(self.names):
            value = people.sub(NAME_HIDDEN, value)
        return value if self.viewer.is_admin else _ACCOUNT_ID.sub(self._shorten, value)

    def optional(self, value: str | None) -> str | None:
        """The same for a text that may be missing."""
        return None if value is None else self.text(value)

    def texts(self, values: Iterable[str]) -> list[str]:
        """The same for a list of texts."""
        return [self.text(str(value)) for value in values]

    def account(self, account_id: str, bank: str) -> str:
        """An account id from its own column. Here we know the bank, so nothing slips through."""
        if account_id == CASH or self.viewer.is_admin or self.viewer.owns(bank):
            return account_id
        return shorten_account(account_id)

    def _shorten(self, match: re.Match[str]) -> str:
        """Shorten one account id found in a sentence, unless it is the viewer's own bank's."""
        owner = BANK_BY_PREFIX[match[1].upper()]
        return match[0] if self.viewer.owns(owner) else shorten_account(match[0])


def shorten_account(account_id: str) -> str:
    """Bank prefix and last two digits: NB-••71."""
    digits = re.sub(r"\D", "", account_id)
    known = account_id[:2].upper() in BANK_BY_PREFIX
    return f"{account_id[:2].upper() if known else '??'}-••{digits[-2:] if len(digits) > 2 else ''}"


@lru_cache(maxsize=512)
def _pattern_of(names: tuple[str, ...]) -> re.Pattern[str] | None:
    """One pattern for all these people: full names, and single parts such as a first name.

    Whole words only, in any capitals, and also inside a file name like `first_last.pdf`.
    Names next to each other become one match, so the text doesn't repeat itself. Parts of
    one or two letters and ordinary words are skipped: they identify nobody, and replacing
    every "the" or "Bank" would ruin the record. Cached, because a page has many texts.
    """
    wanted = set()
    for name in names:
        parts = [part.strip(".,()'\"") for part in name.split()]
        wanted.add(r"\s+".join(map(re.escape, name.split())))
        wanted |= {re.escape(part) for part in parts if len(part) > 2 and not _is_ordinary(part)}
    wanted = {word for word in wanted if word and not _is_ordinary(word)}
    if not wanted:
        return None
    one = "|".join(sorted(wanted, key=len, reverse=True))  # the longest name wins
    return re.compile(
        rf"(?<![^\W_])(?:{one})(?:[\s_]+(?:{one}))*(?![^\W_])",
        re.IGNORECASE,
    )


def _is_ordinary(word: str) -> bool:
    """Whether a word is too common to point at a person, even if it is part of a name."""
    return word.lower() in _ORDINARY_WORDS


def _without_quote(value: str, quote: str) -> str:
    """Remove the quote, also where only its first part was copied."""
    quote = quote.strip()
    if len(quote) < _SHORTEST_QUOTE:
        return value
    while (start := value.find(quote[:_QUOTE_START])) >= 0:
        end = start
        for written, copied in zip(quote, value[start:], strict=False):
            if written != copied:
                break
            end += 1
        value = value[:start] + WORDS_HIDDEN + value[end:]
    return value


def why_step_details_hidden(viewer: Viewer, kind: str, bank: str | None) -> str | None:
    """The sentence shown instead of a step's detail and reason, or None to show them."""
    if viewer.owns(bank):
        return None
    if kind == "MESSAGE":
        return why_message_hidden(viewer, bank)
    if kind in _STEPS_ABOUT_AN_ACCOUNT and bank and not viewer.is_admin:
        return why_account_details_hidden(viewer, bank)
    return None


def why_account_details_hidden(viewer: Viewer, bank: str) -> str | None:
    """The sentence shown instead of facts about another bank's account, or None."""
    if viewer.is_admin or viewer.owns(bank):
        return None
    return f"Only {bank_name(bank)} sees the details of its own account."


# --- Rule 3, and customers' words -----------------------------------------------------------


def why_message_hidden(viewer: Viewer, bank: str | None) -> str | None:
    """Why this viewer can't read a message of that bank's customer, or None if they can."""
    if viewer.owns(bank):
        return None
    if viewer.is_admin:
        return "Customers' names and messages are only for their own bank."
    return f"Written by a customer of {bank_name(bank)}. Only that bank can read it."


def visibility_note(viewer: Viewer, banks: Collection[str], caller_banks: Collection[str]) -> str:
    """What the reader of this case sees and doesn't, and why, in plain words."""
    if viewer.is_admin:
        return (
            "You see this case because you run the service. Customers' names and messages are "
            "hidden: you don't need them to help a bank."
        )
    if viewer.bank in caller_banks:
        why = "You see this case because your customer wrote about it."
    else:
        why = "You see this case because stolen money reached an account at your bank."
    others = sorted(bank_name(bank) for bank in banks if bank != viewer.bank)
    if not others:
        return f"{why} No other bank is involved."
    return (
        f"{why} It also concerns {_and(others)}. You can follow the money there by bank, amount "
        "and time. Account numbers are shortened, and customers' names, messages and account "
        "details are hidden, because they belong to the other bank. It sees your side the same way."
    )


def _and(names: list[str]) -> str:
    """Names as a phrase: A, B and C."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
