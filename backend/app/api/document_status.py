"""Whether a bank document counts today, and the sentence that says why.

Officers can read every document that concerns them, including old ones and one from an
office that may not make rules. Each row must therefore say clearly if it still counts.
This is for reading only. The freeze workflow decides in `domain/rulebook.py`.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime

from app.api.banks import CITY_ZONE, RULE_ISSUERS
from app.infrastructure.db.tables import Run


@dataclass(frozen=True, slots=True)
class DocumentFacts:
    """The parts of a document that decide whether it counts."""

    document_id: str
    issuer: str
    title: str
    effective: date
    replaces: str | None


def city_today(run: Run | None, now: datetime) -> date:
    """The date in the city: from the clock of the latest run, or the real date without one."""
    if run is None or run.starts_at is None:
        return now.astimezone(CITY_ZONE).date()
    at = run.starts_at
    if run.clock_started_at and run.seconds_per_minute:
        at += (now.astimezone(UTC) - run.clock_started_at) * 60 / run.seconds_per_minute
    if run.ends_at:
        at = min(at, run.ends_at)
    return at.astimezone(CITY_ZONE).date()


def replacements(documents: Iterable[DocumentFacts], today: date) -> dict[str, DocumentFacts]:
    """Which document took the place of which. One that is not effective yet replaces nothing."""
    return {d.replaces: d for d in documents if d.replaces and d.effective <= today}


def status_of(
    document: DocumentFacts,
    today: date,
    replaced_by: Mapping[str, DocumentFacts],
    withdrawn: Collection[str],
) -> tuple[bool, str]:
    """(in force, why). The order matters: the most fundamental reason is the one to show."""
    if document.issuer not in RULE_ISSUERS:
        return False, (
            f"{document.issuer} is not one of the five banks or the City Banking Office. "
            "City Notice 1 gives its documents no force."
        )
    if document.document_id in withdrawn:
        return False, "The bank withdrew this document during the latest run."
    if document.effective > today:
        return False, f"Takes effect on {_day(document.effective)}."
    newer = replaced_by.get(document.document_id)
    if newer and newer.issuer == document.issuer:
        return False, f"Replaced by {newer.document_id} on {_day(newer.effective)}."
    return True, f"In force since {_day(document.effective)}."


def _day(day: date) -> str:
    """A date as people write it: 1 June 2027. (Windows has no format code for that.)"""
    return f"{day.day} {day:%B %Y}"
