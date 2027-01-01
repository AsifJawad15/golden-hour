"""Prepares the bank documents once: downloads them, reads the PDFs and finds the rules.

    .venv/Scripts/python scripts/prepare_documents.py                 # with the model
    .venv/Scripts/python scripts/prepare_documents.py --without-model # team's rules only

The result is app/infrastructure/documents/prepared/library.json, which the service loads
at startup. Preparing in advance is fair and safe, because the city promises that the
documents are the same on every server; it saves a hundred downloads and model calls at
the worst moment.

Every rule the model finds is proven against the document and then compared with
tests/llm/expected_policies.json, which the team wrote by hand. Where they differ, or where
no model answers, the team's version is used. Each rule says which of the two it was.
"""

import argparse
import asyncio
import hashlib
import json
import sys
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path
from typing import Any

import httpx

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.application.ports import CallContext, City  # noqa: E402
from app.config import Settings  # noqa: E402
from app.domain.models import Policy  # noqa: E402
from app.infrastructure.city.client import CityClient  # noqa: E402
from app.infrastructure.documents.library import (  # noqa: E402
    BY_MODEL,
    BY_TEAM,
    PREPARED_LIBRARY,
)
from app.infrastructure.documents.policy_json import policy_to_json  # noqa: E402
from app.infrastructure.documents.rule_checks import check_rules, empty_policy  # noqa: E402
from app.infrastructure.documents.rule_reader import RuleReader  # noqa: E402
from app.infrastructure.documents.source import SourceDocument  # noqa: E402
from app.infrastructure.llm.pdf import text_layer  # noqa: E402
from app.infrastructure.llm.recorder import MemoryRecorder  # noqa: E402
from app.infrastructure.llm.router import build_router  # noqa: E402

BY_HAND = BACKEND / "tests" / "llm" / "expected_policies.json"
DOWNLOADS_AT_ONCE = 3
PATIENCE_SECONDS = 120.0  # nobody is waiting, so a busy model may take its time


@dataclass(frozen=True, slots=True)
class Prepared:
    """One document with its text, its rules and where both came from."""

    document: SourceDocument
    source_hash: str  # of the text or the PDF exactly as the city sent it
    text_by: str  # "city" | "pdf text" | "model" | "team"
    policy: Policy | None
    checked_by: str | None
    notes: tuple[str, ...] = ()  # differences and problems, for the person running this


class Preparation:
    """Reads the documents one by one. Keeps the model and the team's file at hand."""

    def __init__(self, city: City, rules: RuleReader, by_hand: dict[str, Any]) -> None:
        """`by_hand` is the content of expected_policies.json."""
        self._city = city
        self._rules = rules
        self._by_hand = by_hand
        self._downloads = asyncio.Semaphore(DOWNLOADS_AT_ONCE)

    async def prepare(self, listed: dict[str, Any]) -> Prepared:
        """Gets the text of one document, then its rules if it may hold any."""
        content, text_by = (listed["body"] or "").encode(), "city"
        pdf_text = ""
        if listed["body"] is None:
            async with self._downloads:
                content = await self._city.document_file(listed["id"])
            pdf_text, text_by = await self._read_pdf(listed["id"], content)
        document = SourceDocument.from_city(listed, pdf_text)
        policy, checked_by, notes = await self._find_rules(document)
        source_hash = hashlib.sha256(content).hexdigest()
        return Prepared(document, source_hash, text_by, policy, checked_by, notes)

    async def _read_pdf(self, document_id: str, pdf: bytes) -> tuple[str, str]:
        """The text layer if there is one, else the model's reading, else the team's."""
        if layer := await text_layer(pdf):
            return layer, "pdf text"
        if read := await self._rules.transcribe(pdf, CallContext()):
            return read, "model"
        return self._by_hand["transcripts"].get(document_id, ""), "team"

    async def _find_rules(
        self, document: SourceDocument
    ) -> tuple[Policy | None, str | None, tuple[str, ...]]:
        """(rules, who checked them, notes). Most documents have no rules at all."""
        if not document.is_official and document.mentions_freezes:
            # Kept without rules, so that a case can say why this paper was set aside.
            return empty_policy(document), BY_TEAM, ("issuer without authority",)
        if not document.may_hold_rules:
            return None, None, ()
        team = self._team_rules(document)
        reading = await self._rules.read(document, None, CallContext())
        if reading.policy is None:
            return team, BY_TEAM if team else None, ("no model answered",)
        if not reading.is_verified:
            return team, BY_TEAM if team else None, reading.problems
        if team is None:
            return reading.policy, BY_MODEL, ("not in the team's file: please check by hand",)
        if differences := _differences(reading.policy, team):
            return team, BY_TEAM, differences
        return reading.policy, BY_MODEL, ()

    def _team_rules(self, document: SourceDocument) -> Policy | None:
        """The hand-written rules, proven by the same checks as the model's."""
        written = self._by_hand["policies"].get(document.document_id)
        if written is None:
            return None
        checked = check_rules(written, document)
        if checked.problems:
            raise SystemExit(f"{document.document_id}, by hand: {checked.problems}")
        return checked.policy


def _differences(found: Policy, expected: Policy) -> tuple[str, ...]:
    """Every field the model read differently from the team. Quotes may differ freely."""
    return tuple(
        f"{field.name}: model {getattr(found, field.name)} / team {getattr(expected, field.name)}"
        for field in fields(Policy)
        if field.name != "quotes" and getattr(found, field.name) != getattr(expected, field.name)
    )


def _entry(prepared: Prepared) -> dict[str, Any]:
    """One document as it is stored in library.json."""
    document = prepared.document
    policy = prepared.policy
    return {
        "document_id": document.document_id,
        "issuer": document.issuer,
        "title": document.title,
        "issued": document.issued.isoformat(),
        "effective": document.effective.isoformat(),
        "replaces": document.replaces,
        "format": document.format,
        "source_hash": prepared.source_hash,
        "text_by": prepared.text_by,
        "body": document.body,
        "policy": policy_to_json(policy) | {"checked_by": prepared.checked_by} if policy else None,
    }


async def main(with_model: bool) -> None:
    """Prepares all documents, prints what was found and writes the file."""
    settings = Settings(_env_file=BACKEND / ".env")
    if not with_model:
        settings = settings.model_copy(update={"gemini_api_key": "", "groq_api_key": ""})
    by_hand = json.loads(BY_HAND.read_text(encoding="utf-8"))
    calls = MemoryRecorder()
    city = CityClient(settings.city_url, settings.city_key, settings.fingerprint_salt)
    async with httpx.AsyncClient() as http:
        router = build_router(settings, http, calls, total_seconds=PATIENCE_SECONDS)
        preparation = Preparation(city, RuleReader(router), by_hand)
        listed = await city.documents()
        prepared = await asyncio.gather(*(preparation.prepare(item) for item in listed))
    await city.close()

    prepared.sort(key=lambda item: item.document.document_id)
    library = {
        "prepared_on": date.today().isoformat(),
        "models": sorted({call.model for call in calls.calls if call.error is None}),
        "documents": [
            _entry(item) for item in sorted(prepared, key=lambda p: p.document.document_id)
        ],
    }
    PREPARED_LIBRARY.parent.mkdir(exist_ok=True)
    PREPARED_LIBRARY.write_text(
        json.dumps(library, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    _print_report(prepared, calls)


def _print_report(prepared: list[Prepared], calls: MemoryRecorder) -> None:
    """Rules found, how they were checked, and every difference worth a second look."""
    for item in prepared:
        if item.policy or item.notes or item.text_by in ("model", "team"):
            name = item.document.document_id
            print(f"{name:7} text by {item.text_by:9} rules checked by {item.checked_by}")
            for note in item.notes:
                print(f"        - {note}")
    print(f"\n{len(prepared)} documents, {sum(bool(p.policy) for p in prepared)} with a policy")
    failed = sum(call.error is not None for call in calls.calls)
    print(f"{len(calls.calls)} model calls, {failed} failed, ${calls.total_usd:f} at list price")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prepare the bank documents.")
    parser.add_argument("--without-model", action="store_true", help="use the team's rules only")
    asyncio.run(main(with_model=not parser.parse_args().without_model))
