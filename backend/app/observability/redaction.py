"""Removes phone numbers and secrets from anything we store or log.

Customers type phone numbers in every possible way, so the pattern is generous about
digits (Latin, Bangla), prefixes (+88, 0088), spaces and dashes, and the city's own
fictional format such as 01XXX-220871. It is strict about what may come before and
after, so that transfer ids, account ids, amounts and dates stay exactly as they were:
the whole investigation depends on them.
"""

import logging
import re
from typing import Any

PHONE_MASK = "[phone]"
SECRET_MASK = "[secret]"

# One Bangla digit becomes one Latin digit, so positions in both texts are the same.
_LATIN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

_GAP = r"[\s._()\-\u2010-\u2015]{0,3}"
_PHONE = re.compile(
    rf"""
    (?<!\d) (?<![A-Za-z]-)          # not inside a number or an id (letters, dash, digits)
    (?<!(?<!\d)\d{{4}}[-_])         # not the month of a date such as 2027-01-31
    (?!\d{{1,2}}[\s._-]\d{{1,2}}[\s._-]\d{{4}}(?!\d))   # not a date such as 01-12-2027
    (?: \( (?=(?:\+|00)?880?\)) )?  # the bracket of (+880)
    (?: (?:\+|00)? 88 {_GAP} 0? | 0 )
    {_GAP} 1 {_GAP} [1-9Xx*]
    (?: {_GAP} [0-9Xx*] ){{8}}
    (?!\d)
    """,
    re.VERBOSE,
)

_SECRET = re.compile(r"(?i)\b(bearer\s+|(?:api[_-]?key|key|token|password|secret)=)[^\s&\"',;]+")

_PHONE_FIELDS = frozenset({"phone", "mobile", "msisdn"})
# The bank's token must survive word for word: it is sent back to connect the bank.
_EXACT_FIELDS = frozenset({"token"})


def mask_phones(text: str) -> str:
    """The same text with every Bangladeshi phone number replaced by `[phone]`."""
    pieces: list[str] = []
    end = 0
    for match in _PHONE.finditer(text.translate(_LATIN_DIGITS)):
        pieces += text[end : match.start()], PHONE_MASK
        end = match.end()
    return "".join(pieces) + text[end:]


def mask_json(value: Any) -> Any:
    """A copy of a JSON value with phone numbers masked at any depth, fit to store."""
    if isinstance(value, str):
        return mask_phones(_storable(value))
    if isinstance(value, dict):
        return {key: _mask_field(key, item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [mask_json(item) for item in value]
    return value


def _storable(text: str) -> str:
    """Postgres refuses these two, and a message we can't store would come back forever."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def _mask_field(key: Any, value: Any) -> Any:
    """A field whose name says "phone" is masked whatever it holds."""
    name = str(key).lower()
    if name in _EXACT_FIELDS:
        return value
    if name in _PHONE_FIELDS and value is not None:
        return PHONE_MASK
    return mask_json(value)


def mask_secrets(text: str) -> str:
    """Hides bearer keys and keys in URLs, which HTTP libraries put in their errors."""
    return _SECRET.sub(rf"\1{SECRET_MASK}", text)


def safe_error(error: BaseException) -> str:
    """An error as one short line that is fit to store and to show.

    Only the first line: database errors put the values of the failed row, such as a
    customer's message, on the lines after it.
    """
    first_line = str(error).split("\n", 1)[0]
    return mask_secrets(mask_phones(f"{type(error).__name__}: {first_line}"))[:300]


class RedactionFilter(logging.Filter):
    """Cleans a record before any handler formats it. Never drops one."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Replaces the record's message by its clean version. True = keep the record."""
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):
            # Searches put names and numbers in the query string; the path alone is enough.
            record.args = tuple(
                arg.split("?", 1)[0] if isinstance(arg, str) else arg for arg in record.args
            )
        record.msg = mask_secrets(mask_phones(record.getMessage()))
        record.args = ()
        return True
