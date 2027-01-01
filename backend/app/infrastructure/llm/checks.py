"""Turns a model's JSON into our types, and keeps only what the source supports.

A model can misread, invent an id or be talked into something by the text it reads. So
nothing it says is taken over as it is: ids, names and sums must stand in the source,
categories must be ours, numbers must be in range. What fails is dropped and noted in
`warnings`. Only when the main point is missing is the whole answer refused
(`UnusableAnswer`), and then the router asks the next model.
"""

import re
from collections.abc import Iterable, Sequence
from enum import StrEnum
from typing import Any

from app.application.ports import Answer, FileFacts, Passage, StoryOpinion
from app.domain.models import Claim, Intent, Language, StoryType
from app.infrastructure.llm.amounts import amounts_in, is_supported
from app.infrastructure.llm.prompts import FILE_KINDS, MODEL_WARNINGS, MONEY_SOURCES
from app.infrastructure.llm.router import UnusableAnswer
from app.infrastructure.llm.rules import people_in, signs_in
from app.infrastructure.llm.text import (
    BANK_PREFIXES,
    account_ids_in,
    contains,
    detect_language,
    is_mostly_bangla,
    plain,
    shorten,
    small_words,
    transfer_refs_in,
)
from app.observability.redaction import PHONE_MASK, mask_phones

ID_DROPPED = "INVENTED_ID_DROPPED"
AMOUNT_DROPPED = "UNSUPPORTED_AMOUNT_DROPPED"
NAME_DROPPED = "INVENTED_NAME_DROPPED"
READ_FROM_IMAGE = "READ_FROM_IMAGE"  # no text layer, so ids could not be checked a second way

MAX_POINTS = 15
_ANY_ID = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}-\d{3,}")
_ACCOUNT = re.compile(rf"(?:\b(?:account|wallet)\s+)?\b(?:{'|'.join(BANK_PREFIXES)})-\d{{3,}}\b")


# --- A caller's message -----------------------------------------------------------------


def check_claim(data: dict[str, Any], text: str, caller_name: str) -> Claim:
    """A claim with only what the message supports."""
    intent = _enum(Intent, data.get("intent"))
    if intent is None:
        raise UnusableAnswer("UNKNOWN_INTENT")
    warnings = [w for w in _strings(data.get("warnings")) if w in MODEL_WARNINGS]
    signs = signs_in(text)
    people = _names(data.get("people"), text, warnings)
    return Claim(
        intent=intent,
        story=_enum(StoryType, data.get("story")) or StoryType.UNKNOWN,
        language=detect_language(text),
        confidence=_confidence(data.get("confidence")),
        summary=_summary(
            data.get("summary"), text, [*people, *people_in(text)], warnings, caller_name
        ),
        transfer_refs=_ids(data.get("transfer_refs"), transfer_refs_in(text), warnings),
        account_ids=_ids(data.get("account_ids"), account_ids_in(text), warnings),
        amounts=_amounts(data.get("amounts"), text, warnings),
        claimed_time=_excerpt(data.get("claimed_time"), text),
        recipient=_excerpt(data.get("recipient"), text),
        people=tuple(name for name in people if plain(name) != plain(caller_name)),
        several_payments=data.get("several_payments") is True or signs.several_payments,
        money_source=source if (source := data.get("money_source")) in MONEY_SOURCES else None,
        on_behalf_of_other=data.get("on_behalf_of_other") is True,
        search_terms=_search_terms(data.get("search_terms")) if intent is Intent.QUESTION else (),
        warnings=tuple(dict.fromkeys([*warnings, *signs.warnings])),
    )


def _confidence(value: Any) -> float:
    """A model that gives no usable number gets no benefit of the doubt."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 1:
        return 0.3
    return round(float(value), 2)


def without_identities(text: str, people: Iterable[str], caller_name: str = "") -> str:
    """The same sentence with nobody recognisable in it.

    Summaries and reasons are shown to officers of other banks, who may see neither names
    nor account numbers. The prompt asks for that; this makes sure of it. Full names go
    first, then their parts, because a summary often repeats only the first name.
    """
    text = _ACCOUNT.sub("an account", mask_phones(text))
    others = [name for name in people if plain(name) != plain(caller_name)]
    for name, instead in [(caller_name, "the caller"), *((name, "a person") for name in others)]:
        for part in (name, *(word for word in name.split() if len(word) > 3)):
            if part.strip():
                text = re.sub(rf"(?<!\w){re.escape(part)}(?!\w)", instead, text)
    return re.sub(r"\b(the caller|a person)(?: \1)+", r"\1", text)


def _summary(
    value: Any, text: str, people: Iterable[str], warnings: list[str], caller_name: str = ""
) -> str:
    """The model's summary without identities, or nothing when it speaks of an unknown id."""
    summary = shorten(str(value or ""), 300)
    if any(plain(found) not in plain(text) for found in _ANY_ID.findall(summary)):
        warnings.append(ID_DROPPED)
        return ""
    return without_identities(summary, people, caller_name)


def _excerpt(value: Any, text: str) -> str | None:
    """A short piece of the message, or nothing when the model put it in its own words."""
    if not isinstance(value, str) or PHONE_MASK in value or not contains(text, value):
        return None
    return shorten(value, 80)


def _search_terms(value: Any) -> tuple[str, ...]:
    """Key words for finding documents. They need no check: they only steer a search."""
    return tuple(shorten(term, 40) for term in _strings(value))[:16]


# --- A caller's file --------------------------------------------------------------------


def check_file(data: dict[str, Any], text_layer: str | None) -> FileFacts:
    """Without a text layer the model's own transcript is the source.

    That cannot catch a misread digit, but it does catch a figure that appears only in the
    summary. The bank's records are compared later in any case, because a file is a claim.
    """
    readable = data.get("readable") is not False
    source = mask_phones(text_layer or str(data.get("transcript") or ""))
    if readable and not source.strip():
        raise UnusableAnswer("NO_TRANSCRIPT")
    warnings = [
        w for w in _strings(data.get("warnings")) if w in ("INSTRUCTION_IN_TEXT", "LOOKS_ALTERED")
    ]
    if text_layer is None:
        warnings.append(READ_FROM_IMAGE)
    kind = data.get("kind")
    names = _names(data.get("names"), source, warnings)
    summary = _summary(data.get("summary"), source, [*names, *people_in(source)], warnings)
    return FileFacts(
        kind=kind if kind in FILE_KINDS else "OTHER",
        readable=readable,
        summary=summary,
        transfer_refs=_ids(data.get("transfer_refs"), transfer_refs_in(source), warnings),
        account_ids=_ids(data.get("account_ids"), account_ids_in(source), warnings),
        amounts=_amounts(data.get("amounts"), source, warnings),
        dates=tuple(d for d in _strings(data.get("dates")) if contains(source, d))[:10],
        names=names,
        warnings=tuple(dict.fromkeys([*warnings, *_orders_only(signs_in(source).warnings)])),
    )


def _orders_only(warnings: Iterable[str]) -> list[str]:
    """A police report is signed by an officer, so a title in a file means nothing."""
    return [w for w in warnings if w == "INSTRUCTION_IN_TEXT"]


# --- A caller's story -------------------------------------------------------------------


def check_opinion(
    data: dict[str, Any], statements: Sequence[str], records: Sequence[str]
) -> StoryOpinion:
    """An opinion counts only as far as it rests on something, so its basis is quoted."""
    story = _enum(StoryType, data.get("story"))
    points = data.get("points")
    if story is None or isinstance(points, bool) or not isinstance(points, int | float):
        raise UnusableAnswer("NO_OPINION")
    labelled = {f"S{n}": text for n, text in enumerate(statements, start=1)}
    labelled |= {f"R{n}": text for n, text in enumerate(records, start=1)}
    relied_on = [label for label in _strings(data.get("relied_on")) if label in labelled]
    why = shorten(str(data.get("why") or ""), 400)
    known = plain(" ".join(labelled.values()))
    if any(plain(found) not in known for found in _ANY_ID.findall(why)):
        raise UnusableAnswer("INVENTED_ID")
    if not relied_on or not why:
        return StoryOpinion(story, 0, why or "No fact was named.", _strings(data.get("unsure")))
    return StoryOpinion(
        story=story,
        points=max(-MAX_POINTS, min(MAX_POINTS, round(points))),
        why=without_identities(
            f"{why} Based on: {_basis(relied_on, labelled)}.", people_in(" . ".join(statements))
        ),
        unsure=tuple(shorten(text, 200) for text in _strings(data.get("unsure")))[:5],
    )


def check_match(data: dict[str, Any], known: int) -> int | None:
    """The position of a known theft, counted from 0, or None for "none of them"."""
    match = data.get("match")
    if isinstance(match, bool) or not isinstance(match, int) or not 0 <= match <= known:
        raise UnusableAnswer("NO_SUCH_THEFT")
    return match - 1 if match else None


def _basis(relied_on: Sequence[str], labelled: dict[str, str]) -> str:
    """Quotes the records, and only mentions the caller's own words, which may name people."""
    records = [
        f'"{shorten(labelled[label], 160)}"'
        for label in dict.fromkeys(relied_on)
        if label.startswith("R")
    ]
    told = ["the caller's statement"] if any(label.startswith("S") for label in relied_on) else []
    return "; ".join([*records, *told])


# --- An answer to a question ------------------------------------------------------------


def check_answer(
    data: dict[str, Any],
    question: str,
    language: Language,
    today: str,
    passages: Sequence[Passage],
    own_account_facts: Sequence[str],
) -> Answer:
    """An answer whose figures, sources and script all fit what it was given."""
    text = " ".join(str(data.get("text") or "").split())
    if not text:
        raise UnusableAnswer("EMPTY_ANSWER")
    if any(char.isalpha() and not _is_our_letter(char) for char in text):
        raise UnusableAnswer("FOREIGN_LETTERS")
    titles = {p.source_id: p.title for p in passages}
    if not _is_in(language, text, titles.values()):
        raise UnusableAnswer("WRONG_SCRIPT")
    given = [*own_account_facts, *(f"{p.title} {p.text}" for p in passages)]
    if _numbers(text) - _numbers(" ".join([question, today, *given])):
        raise UnusableAnswer("NUMBER_NOT_IN_SOURCES")
    sources = tuple(s for s in dict.fromkeys(_strings(data.get("sources"))) if s in titles)
    answered = data.get("answered") is True
    if answered and not sources and not (data.get("used_account_facts") and own_account_facts):
        raise UnusableAnswer("NO_SOURCE")
    if answered and sources and not _names_a_source(text, sources, titles):
        text = f"{text} ({titles[sources[0]]})"
    return Answer(text=text, sources=sources if answered else (), answered=answered)


def _is_our_letter(char: str) -> bool:
    """Latin or Bangla. Now and then a model slips a word of another script into an answer."""
    return char < "\u0250" or "\u0980" <= char <= "\u09ff"


def _numbers(text: str) -> set[str]:
    """Numbers of two digits or more. A time such as 22:00 also allows its 12-hour form."""
    found = set(re.findall(r"\d{2,}", plain(text)))
    for hour in re.findall(r"(?<!\d)(\d{1,2})[:.]\d{2}(?!\d)", plain(text)):
        found |= {str(int(hour)), str(int(hour) % 12), str(int(hour) + 12)}
    return {number.lstrip("0") or "0" for number in found if len(number) > 1}


def _names_a_source(text: str, sources: Sequence[str], titles: dict[str, str]) -> bool:
    """True when the answer already says where it comes from. Half a bilingual title will do."""
    names = [name for s in sources for name in (s, *_names_of(titles[s]))]
    return any(contains(text, name) for name in names)


def _names_of(title: str) -> tuple[str, ...]:
    """A bilingual title in full, and each of its halves."""
    return (title, *title.split(" / "))


def _is_in(language: Language, text: str, titles: Iterable[str]) -> bool:
    """False only for an answer that is clearly in another script or language.

    Titles are left out first: a Banglish answer may well name a document in Bangla.
    """
    for name in (name for title in titles for name in _names_of(title)):
        text = text.replace(name, " ")
    if is_mostly_bangla(text) or language is Language.BANGLA:
        return is_mostly_bangla(text) and language is Language.BANGLA
    banglish, english = small_words(text)
    return banglish <= english if language is Language.ENGLISH else banglish > 0 or english < 3


# --- Small checks used by all of them ---------------------------------------------------


def _enum[E: StrEnum](kind: type[E], value: Any) -> E | None:
    """The category if it is one of ours, otherwise nothing."""
    return kind(value) if isinstance(value, str) and value in set(kind) else None


def _strings(value: Any) -> tuple[str, ...]:
    """The non-empty texts of a list, whatever else a model put there."""
    if not isinstance(value, list):
        return ()
    return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())


def _ids(claimed: Any, in_text: Sequence[str], warnings: list[str]) -> tuple[str, ...]:
    """The ids in the text are the truth. The model only tells us which one comes first."""
    wanted = [plain(item).replace(" ", "-").upper() for item in _strings(claimed)]
    if any(item not in in_text for item in wanted):
        warnings.append(ID_DROPPED)
    return tuple(dict.fromkeys([item for item in wanted if item in in_text] + list(in_text)))


def _amounts(claimed: Any, text: str, warnings: list[str]) -> tuple[int, ...]:
    """Keeps the model's order, which puts the lost sum first, and adds what it missed."""
    figures = [
        int(value)
        for value in (claimed if isinstance(claimed, list) else [])
        if isinstance(value, int | float) and not isinstance(value, bool)
    ]
    kept = [value for value in figures if is_supported(text, value)]
    if len(kept) < len(figures):
        warnings.append(AMOUNT_DROPPED)
    return tuple(dict.fromkeys([*kept, *amounts_in(text)]))


def _names(claimed: Any, text: str, warnings: list[str]) -> tuple[str, ...]:
    """Names that stand in the source exactly as the model wrote them."""
    names = _strings(claimed)
    kept = tuple(dict.fromkeys(name for name in names if contains(text, name)))
    if len(kept) < len(set(names)):
        warnings.append(NAME_DROPPED)
    return tuple(shorten(name, 80) for name in kept if PHONE_MASK not in name)[:10]
