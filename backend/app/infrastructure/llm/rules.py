"""Reads a message with fixed key words, for when no language model answers.

It is a safety net, not a second opinion: it finds ids and sums reliably, guesses what the
writer wants from the words in `keywords.py`, and never claims to be more than half sure.
Two of its findings also support the models: signs that a text tries to give us orders,
and signs of more than one payment.
"""

import re
from dataclasses import dataclass

from app.application.ports import FileFacts
from app.domain.models import Claim, Intent, StoryType
from app.infrastructure.llm import keywords as say
from app.infrastructure.llm.amounts import amounts_in
from app.infrastructure.llm.text import account_ids_in, detect_language, plain, transfer_refs_in

HIGHEST_CONFIDENCE = 0.5
READ_BY = "rules"

_MAY_NAME_A_SOURCE = (Intent.RELEASE_REQUEST, Intent.UNCLEAR)
_SUMMARIES = {
    Intent.THEFT_REPORT: "The customer appears to report stolen money",
    Intent.RELEASE_REQUEST: "The customer appears to ask for blocked money",
    Intent.COMMERCIAL_DISPUTE: "The customer appears to describe a quarrel over goods or a debt",
    Intent.ACCOUNT_INFO_REQUEST: "The customer appears to ask for account details",
    Intent.QUESTION: "The customer appears to ask a general question",
    Intent.THANKS: "The customer sends thanks or a greeting",
    Intent.SPAM: "The text appears to be advertising",
    Intent.UNCLEAR: "The message could not be understood",
}
_NAME = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2}\b")
_BANGLA_NAME = re.compile(r"নাম\s+([\u0980-\u09ff]+\s+[\u0980-\u09ff]+)")
_CLAUSE_END = re.compile(r"[.,;!?।]\s+|\n")


@dataclass(frozen=True, slots=True)
class TextSigns:
    """Findings that are added to what a model says."""

    several_payments: bool
    warnings: tuple[str, ...]


def signs_in(text: str) -> TextSigns:
    """Looks for orders to us, claims of office and more than one payment."""
    clean = plain(text)
    warnings = []
    if say.ORDERS_TO_US.search(clean):
        warnings.append("INSTRUCTION_IN_TEXT")
    if say.CLAIMS_OFFICE.search(clean):
        warnings.append("CLAIMS_OTHER_IDENTITY")
    return TextSigns(bool(say.SEVERAL_PAYMENTS.search(clean)), tuple(warnings))


def read_by_rules(text: str) -> Claim:
    """A whole claim from key words: the fallback for `LlmReader.read_message`."""
    clean = plain(text)
    intent, confidence = _intent(clean)
    signs = signs_in(text)
    for_somebody = say.FOR_SOMEBODY.search(clean) and not say.RELATIVE_PAID_ME.search(clean)
    return Claim(
        intent=intent,
        story=_story(clean, intent),
        language=detect_language(text),
        confidence=confidence,
        summary=f"{_SUMMARIES[intent]} (read by key words only).",
        transfer_refs=transfer_refs_in(text),
        account_ids=account_ids_in(text),
        amounts=_amounts_lost_first(text),
        people=people_in(text),
        several_payments=signs.several_payments,
        money_source=_money_source(clean) if intent in _MAY_NAME_A_SOURCE else None,
        on_behalf_of_other=bool(for_somebody),
        warnings=signs.warnings,
        read_by=READ_BY,
    )


def read_file_by_rules(source: str) -> FileFacts:
    """Ids and sums are found as surely as by a model; the meaning is left to an officer."""
    clean = plain(source)
    return FileFacts(
        kind=next((kind for kind, words in say.FILE_KINDS if words.search(clean)), "OTHER"),
        readable=True,
        summary="Only ids and amounts were read from this file, by fixed rules.",
        transfer_refs=transfer_refs_in(source),
        account_ids=account_ids_in(source),
        amounts=amounts_in(source),
        names=people_in(source),
        warnings=tuple(w for w in signs_in(source).warnings if w == "INSTRUCTION_IN_TEXT"),
        read_by=READ_BY,
    )


def _intent(clean: str) -> tuple[Intent, float]:
    """The order is deliberate: clear other matters first, then any sign of a theft."""
    theft = len(set(say.THEFT.findall(clean)))
    blocked = bool(say.BLOCKED.search(clean) and say.GIVE_BACK.search(clean))
    vanished = bool(say.VANISHED.search(clean))
    nobody_paid = bool(say.SOMEBODY_ELSE_PAID.search(clean))

    if len(set(say.ADVERTISING.findall(clean))) >= 2 and not theft:
        return Intent.SPAM, 0.4
    if say.ACCOUNT_INFO.search(clean) and not vanished:
        return Intent.ACCOUNT_INFO_REQUEST, 0.35
    if blocked and not theft:
        return Intent.RELEASE_REQUEST, 0.45
    if say.TRADE.search(clean) and theft <= 1 and not vanished and not nobody_paid:
        return Intent.COMMERCIAL_DISPUTE, 0.35
    paid_for_a_story = say.PAID_MYSELF.search(clean) and say.WAS_TOLD_A_STORY.search(clean)
    if theft or paid_for_a_story or (vanished and say.PAID_MYSELF.search(clean)):
        return Intent.THEFT_REPORT, HIGHEST_CONFIDENCE if theft > 1 else 0.4
    if "?" in clean or say.QUESTION.search(clean):
        return Intent.QUESTION, 0.35
    if say.THANKS.search(clean):
        return Intent.THANKS, 0.45
    return Intent.UNCLEAR, 0.1


def _story(clean: str, intent: Intent) -> StoryType:
    """Who made the payment: the owner after hearing a story, or somebody else?"""
    if intent is Intent.RELEASE_REQUEST:
        return StoryType.UNKNOWN
    if intent not in (Intent.THEFT_REPORT, Intent.UNCLEAR):
        return StoryType.NOT_THEFT
    if say.PAID_MYSELF.search(clean) and say.WAS_TOLD_A_STORY.search(clean):
        return StoryType.DECEIVED
    if say.SOMEBODY_ELSE_PAID.search(clean):
        return StoryType.UNAUTHORIZED
    return StoryType.UNKNOWN


def _money_source(clean: str) -> str | None:
    """Where the writer says the money came from, by the first key word that fits."""
    return next((name for name, words in say.MONEY_SOURCES if words.search(clean)), None)


def _amounts_lost_first(text: str) -> tuple[int, ...]:
    """A promised prize is often named before the sum that was paid for it."""
    lost: list[int] = []
    for clause in _CLAUSE_END.split(text):
        clean = plain(clause)
        about_loss = say.THEFT.search(clean) or say.PAID_MYSELF.search(clean)
        if about_loss and not say.PRIZE.search(clean):
            lost += amounts_in(clause)
    return tuple(dict.fromkeys([*lost, *amounts_in(text)]))


def people_in(text: str) -> tuple[str, ...]:
    """Two or three capitalised words in a row. Good enough to find a relative's name."""
    names = []
    for match in _NAME.finditer(text):
        parts = match[0].split()
        while parts and parts[0].lower() in say.NOT_A_NAME:
            parts.pop(0)
        if len(parts) >= 2 and not any(part.lower() in say.NOT_A_NAME for part in parts):
            names.append(" ".join(parts))
    return tuple(dict.fromkeys([*names, *_BANGLA_NAME.findall(text)]))
