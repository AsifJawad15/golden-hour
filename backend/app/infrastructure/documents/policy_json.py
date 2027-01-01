"""`Policy` to and from JSON, for the database and for the prepared library."""

from dataclasses import asdict
from datetime import date, datetime, time
from typing import Any

from app.domain.models import (
    EvidenceKind,
    FreezeKind,
    FreezeRule,
    NightChannel,
    Policy,
    ReleaseRule,
    UsualActivity,
)


def policy_to_json(policy: Policy) -> dict[str, Any]:
    """`withdrawn_at` is left out: it belongs to one run, not to the document."""
    data = _jsonable(asdict(policy))
    del data["withdrawn_at"]
    return data


def policy_from_json(data: dict[str, Any], withdrawn_at: datetime | None = None) -> Policy:
    """The policy back from JSON. Keys it does not know, such as `checked_by`, are ignored."""
    release, night = data["release_rule"], data["night_channel"]
    return Policy(
        document_id=data["document_id"],
        issuer=data["issuer"],
        title=data["title"],
        issued=date.fromisoformat(data["issued"]),
        effective=date.fromisoformat(data["effective"]),
        is_circular=data["is_circular"],
        replaces=data["replaces"],
        freeze_rules=tuple(_freeze_rule(rule) for rule in data["freeze_rules"]),
        release_rule=release
        and ReleaseRule(basis=release["basis"], evidence=_evidence(release["evidence"])),
        night_channel=night
        and NightChannel(
            document_id=night["document_id"],
            start=time.fromisoformat(night["start"]),
            end=time.fromisoformat(night["end"]),
        ),
        usual_activity=tuple(UsualActivity(**row) for row in data["usual_activity"]),
        quotes=tuple(data["quotes"]),
        withdrawn_at=withdrawn_at,
        uncertain=data.get("uncertain", False),
    )


def _freeze_rule(data: dict[str, Any]) -> FreezeRule:
    """One freeze rule with its words turned back into our categories."""
    return FreezeRule(
        **data
        | {
            "kind": FreezeKind(data["kind"]),
            "evidence": _evidence(data["evidence"]),
            "confirm_evidence": _evidence(data["confirm_evidence"]),
        }
    )


def _evidence(names: list[str]) -> tuple[EvidenceKind, ...]:
    """Names of evidence as categories."""
    return tuple(EvidenceKind(name) for name in names)


def _jsonable(value: Any) -> Any:
    """Turns dates, times and tuples into what JSON knows, at any depth."""
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, date | time):
        return value.isoformat()
    return value
