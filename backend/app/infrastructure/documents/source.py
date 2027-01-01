"""A bank document as we received it, before anyone has read rules out of it."""

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Self

from app.domain.models import CITY_OFFICE, Bank

OFFICIAL_ISSUERS = frozenset({*(bank.value for bank in Bank), CITY_OFFICE})

_MENTIONS_FREEZE = re.compile(r"freez|frozen|ফ্রিজ", re.IGNORECASE)
# What every real freeze rule names, and what a mere "see the fraud manual" never does.
_NAMES_TERMS = re.compile(
    r"\btrace\b|ট্রেস|as the basis|ভিত্তি হিসেবে|channel[^.\n]*\bNIGHT\b", re.IGNORECASE
)
_CIRCULAR_ID = re.compile(r"[A-Z]{2}-C\d+")
_CIRCULAR_TITLE = re.compile(r"circular|সার্কুলার", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SourceDocument:
    """The document's own data and text, and a few cheap questions about it."""

    document_id: str
    issuer: str
    title: str
    issued: date
    effective: date
    replaces: str | None
    format: str  # TEXT | PDF
    body: str  # the text, or what was read from the PDF

    @classmethod
    def from_city(cls, document: dict[str, Any], pdf_text: str = "") -> Self:
        """The city gives the text in `body`, or null there and a PDF to download."""
        return cls(
            document_id=document["id"],
            issuer=document["issuer"],
            title=document["title"],
            issued=date.fromisoformat(document["issued"]),
            effective=date.fromisoformat(document["effective"]),
            replaces=document.get("replaces"),
            format="TEXT" if document.get("body") else "PDF",
            body=document.get("body") or pdf_text,
        )

    @property
    def is_official(self) -> bool:
        """City Notice 1: a document from anyone else has no force, however urgent it sounds."""
        return self.issuer in OFFICIAL_ISSUERS

    @property
    def is_circular(self) -> bool:
        """A circular wins over a manual (City Notice 1, point 3)."""
        return bool(_CIRCULAR_ID.fullmatch(self.document_id) or _CIRCULAR_TITLE.search(self.title))

    @property
    def mentions_freezes(self) -> bool:
        """True when the word freeze occurs at all."""
        return bool(_MENTIONS_FREEZE.search(self.body))

    @property
    def may_hold_rules(self) -> bool:
        """A cheap filter: of a hundred documents, only a dozen are worth a model call."""
        return self.is_official and self.mentions_freezes and bool(_NAMES_TERMS.search(self.body))
