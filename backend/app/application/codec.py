"""Turn domain objects into JSON for the database and back."""

from dataclasses import asdict
from typing import Any

from app.domain.models import (
    Assessment,
    CallerInfo,
    Claim,
    EvidenceItem,
    EvidenceKind,
    Intent,
    Language,
    Reason,
    StoryType,
)
from app.infrastructure.db.tables import Evidence


def claim_to_json(claim: Claim) -> dict[str, Any]:
    """Claim to plain JSON, for the database."""
    return asdict(claim)


def claim_from_json(raw: dict[str, Any]) -> Claim:
    """The same claim back from the database, with its enums and tuples."""
    data = {k: tuple(v) if isinstance(v, list) else v for k, v in raw.items()}
    data["intent"] = Intent(data["intent"])
    data["story"] = StoryType(data["story"])
    data["language"] = Language(data["language"])
    return Claim(**data)


def reasons_to_json(reasons: tuple[Reason, ...]) -> list[dict[str, Any]]:
    """Scored reasons to plain JSON, for the portal."""
    return [asdict(r) for r in reasons]


def assessment_text(assessment: Assessment) -> str:
    """The scored reasons as one readable paragraph, strongest first."""
    ordered = sorted(assessment.reasons, key=lambda r: -abs(r.points))
    return " ".join(f"{r.text.rstrip('.')} ({r.points:+d})." for r in ordered)


def evidence_item(row: Evidence) -> EvidenceItem:
    """A stored piece of evidence in the form the bank rules work with."""
    return EvidenceItem(
        evidence_id=row.evidence_id,
        kind=EvidenceKind(row.kind),
        info=CallerInfo(row.info) if row.info else None,
        account_id=row.account_id,
        amount=(row.facts or {}).get("amount"),
    )
