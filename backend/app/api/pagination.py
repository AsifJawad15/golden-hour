"""Pages that stay correct while new rows arrive during a live run.

A page starts after the last row of the previous one ("keyset"), not at a row number.
With row numbers, every new case would push an old one onto the next page again.
"""

import base64
import uuid
from datetime import UTC, datetime

from app.api.errors import ApiError

PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


def encode_cursor(*position: object) -> str:
    """Pack the position of the last row into a short text that is safe in an address."""
    return base64.urlsafe_b64encode("|".join(map(str, position)).encode()).decode().rstrip("=")


def decode_case_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """Read the position in a list of cases: when it was created, and its id."""
    try:
        at, case_id = _decode(cursor).split("|")
        return datetime.fromisoformat(at).astimezone(UTC), uuid.UUID(case_id)
    except ValueError as error:
        raise _bad_cursor() from error


def decode_step_cursor(cursor: str) -> int:
    """Read the position in a list of steps: the id of the last one shown."""
    step_id = _decode(cursor)
    if not step_id.isascii() or not step_id.isdigit() or len(step_id) > 18:
        raise _bad_cursor()
    return int(step_id)


def _decode(cursor: str) -> str:
    """Undo the packing. Anything that we didn't make ourselves is refused."""
    try:
        return base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
    except ValueError as error:  # also covers bytes that are not text
        raise _bad_cursor() from error


def _bad_cursor() -> ApiError:
    """The answer to a cursor that somebody changed or cut off."""
    return ApiError(400, "BAD_CURSOR", "This page link is not valid. Start from the first page.")
