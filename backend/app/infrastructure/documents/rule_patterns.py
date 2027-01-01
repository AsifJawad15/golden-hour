"""Updates a withdrawn rule from its replacement with fixed patterns, without a model.

A bank can replace a rule in the middle of a night when no model answers. Then the old rule
is the best starting point: a replacement usually changes one or two things and says that
the rest stays. So we copy the old rule, cite the new document, and change only what the
new text states clearly in English or Bangla.

The result is uncertain by nature and is stored as such. Where the text leaves a doubt we
keep the stricter reading: asking for one paper too many costs minutes, and a refused
request costs the same minutes and the freeze.
"""

import re
from dataclasses import dataclass, replace
from datetime import time

from app.domain.models import (
    EvidenceKind,
    FreezeKind,
    FreezeRule,
    NightChannel,
    Policy,
    ReleaseRule,
)
from app.infrastructure.documents.rule_checks import EVIDENCE_WORDS, empty_policy
from app.infrastructure.documents.source import SourceDocument
from app.infrastructure.llm.amounts import amounts_in, minutes_in
from app.infrastructure.llm.text import plain

_SENTENCE_END = re.compile(r"(?<=[.।!?])\s+|\n")
_DOCUMENT_ID = re.compile(r"\b[A-Z]{2}-[A-Z]\d+\b")

# All patterns below run on `plain` text: lower case, Latin digits, no Markdown.
_CITE = re.compile(r"\bcite\b|as the basis|ভিত্তি")
_REFUSED = re.compile(r"refus|withdrawn|no longer|বাতিল")
_RELEASE = re.compile(r"\breleas|\blift|তুলে নে|তুলে নি|ছেড়ে দে")
_CONFIRM = re.compile(r"\bconfirm|নিশ্চিত কর")
_CASH = re.compile(r"\bcash\b|withdraw(?!n)|নগদ|তোলা যায়")
_NOT_NEEDED = re.compile(
    r"\bno longer\b|\bnot (?:be )?(?:needed|required)|\bwithout\b|\bno (?:trace|account check|"
    r"statement|police report)|ছাড়াই|লাগবে না|দরকার নেই|আর লাগে না"
)
_ABOVE = re.compile(r"\babove\b|\bover\b|more than|larger|বেশি")
_ALWAYS = re.compile(
    r"\bevery\b|\bany amount|whatever the amount|\balways\b|প্রতিটি|যেকোনো পরিমাণ|সব "
)
_LIMIT = re.compile(r"\bup to\b|\bat most\b|\bmaximum\b|\blimit\b|no more than|সর্বোচ্চ|সীমা|পর্যন্ত")
_NO_LIMIT = re.compile(
    r"\bno (?:upper |amount |maximum )?limit|any amount|whatever the amount|সীমা নেই|যেকোনো পরিমাণ"
)
_OWN_AUTHORITY = re.compile(r"own authority|\bapprov|অনুমোদন")
_ONE_REQUEST = re.compile(
    r"one (?:freeze )?request per account|second request|do not split|একটির বেশি অনুরোধ|ভাগ করবেন না"
)
_MANY_REQUESTS = re.compile(r"(?:separate|several) requests|আলাদা (?:আলাদা )?অনুরোধ")
_LASTS = re.compile(r"\blasts?\b|\bvalid\b|\bends? after\b|মেয়াদ|থাকবে|থাকে")
_NEVER_RENEWED = re.compile(r"(?:cannot|can't|not) be renewed|বাড়ানো যা(?:বে|য়) না|বাড়বে না")
_RENEWED = re.compile(r"\brenew|\bextend|মেয়াদ বাড়|বাড়ানো যা")
_TEMPORARY = re.compile(r"\btemporary\b|অস্থায়ী")
_TIME = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")


@dataclass(frozen=True, slots=True)
class _Sentence:
    """One sentence twice: as printed, for quoting, and in plain form, for matching."""

    original: str
    plain: str

    def says(self, pattern: re.Pattern[str]) -> bool:
        """True when the pattern occurs in the sentence."""
        return bool(pattern.search(self.plain))

    def evidence(self) -> set[EvidenceKind]:
        """The kinds of evidence the sentence names."""
        return {kind for kind, pattern in EVIDENCE_WORDS.items() if pattern.search(self.plain)}


def update_by_patterns(document: SourceDocument, previous: Policy | None) -> Policy:
    """The previous policy under the new document's id, with every clear change applied."""
    sentences = [
        _Sentence(" ".join(part.split()), plain(part))
        for part in _SENTENCE_END.split(document.body)
        if part.strip()
    ]
    # Releases and confirms have evidence rules of their own, so they are read apart.
    about_release = [s for s in sentences if s.says(_RELEASE) and not s.says(_CONFIRM)]
    about_confirm = [s for s in sentences if s.says(_CONFIRM)]
    about_freeze = [s for s in sentences if s not in about_release and s not in about_confirm]
    basis = _basis(document, sentences)
    return replace(
        empty_policy(document),
        freeze_rules=tuple(
            _update(rule, basis, about_freeze, about_confirm)
            for rule in _starting_rules(document, previous, sentences)
        ),
        release_rule=_release_rule(document, previous, about_release),
        night_channel=_night_channel(document, previous, sentences),
        usual_activity=previous.usual_activity if previous else (),
        quotes=tuple(s.original for s in sentences if s.evidence() or s.says(_LIMIT))[:12],
    )


def _starting_rules(
    document: SourceDocument, previous: Policy | None, sentences: list[_Sentence]
) -> tuple[FreezeRule, ...]:
    """The old rules, or the strictest simple rule when there is no old document."""
    if previous and previous.freeze_rules:
        return previous.freeze_rules
    if previous or not document.may_hold_rules:
        return ()  # the old document had no freeze rule, so neither does its replacement
    temporary = any(s.says(_TEMPORARY) for s in sentences)
    kind = FreezeKind.TEMPORARY if temporary else FreezeKind.PERMANENT
    return (FreezeRule(document.document_id, kind, (EvidenceKind.TRACE,)),)


def _basis(document: SourceDocument, sentences: list[_Sentence]) -> str:
    """Usually the new document itself, but a circular may say to cite the manual."""
    for sentence in sentences:
        named = _DOCUMENT_ID.findall(sentence.original)
        if named and sentence.says(_CITE) and not sentence.says(_REFUSED):
            return document.document_id if document.document_id in named else named[-1]
    return document.document_id


def _update(
    rule: FreezeRule, basis: str, requests: list[_Sentence], confirms: list[_Sentence]
) -> FreezeRule:
    """One old rule with the new basis and every change the sentences state."""
    rule = replace(rule, basis=basis, evidence=_evidence(rule.evidence, requests))
    for sentence in requests:
        rule = _with_amounts(rule, sentence)
        rule = _with_repeats_and_time(rule, sentence)
    return _with_confirm(rule, confirms)


def _evidence(
    before: tuple[EvidenceKind, ...], sentences: list[_Sentence]
) -> tuple[EvidenceKind, ...]:
    """Adds what is asked for, and removes only what is plainly no longer needed."""
    kinds = set(before)
    for sentence in sentences:
        if sentence.says(_NOT_NEEDED):
            kinds -= sentence.evidence()
        elif not sentence.says(_ABOVE):
            kinds |= sentence.evidence()
    # Papers depend on the amount, and the amounts say when they are needed.
    kinds -= {EvidenceKind.FILE, EvidenceKind.APPROVAL}
    return tuple(kind for kind in EvidenceKind if kind in kinds) or (EvidenceKind.TRACE,)


def _with_amounts(rule: FreezeRule, sentence: _Sentence) -> FreezeRule:
    """Reads limits: for one request, for a police report and for an approval."""
    if sentence.says(_CASH):
        return rule  # the limit on cash withdrawals is not a limit on freezes
    amounts = amounts_in(sentence.original)
    if EvidenceKind.FILE in sentence.evidence():
        if sentence.says(_NOT_NEEDED):
            return replace(rule, police_report_above=None)
        if amounts and sentence.says(_ABOVE):
            return replace(rule, police_report_above=min(amounts))
        return replace(rule, police_report_above=0) if sentence.says(_ALWAYS) else rule
    if sentence.says(_NO_LIMIT):
        return replace(rule, max_per_request=None)
    if amounts and sentence.says(_OWN_AUTHORITY):
        return replace(rule, approval_above=max(amounts), max_per_request=None)
    if amounts and sentence.says(_LIMIT):
        return replace(rule, max_per_request=max(amounts))
    return rule


def _with_repeats_and_time(rule: FreezeRule, sentence: _Sentence) -> FreezeRule:
    """Reads whether a second request is allowed, and how long a temporary freeze lasts."""
    if sentence.says(_ONE_REQUEST):
        rule = replace(rule, one_request_per_account=True)
    elif sentence.says(_MANY_REQUESTS):
        rule = replace(rule, one_request_per_account=False)
    if rule.kind is not FreezeKind.TEMPORARY:
        return rule
    minutes = minutes_in(sentence.original)
    if minutes and sentence.says(_LASTS):
        rule = replace(rule, lasts_minutes=minutes[0])
    if sentence.says(_NEVER_RENEWED):
        return replace(rule, renewable=False)
    return replace(rule, renewable=True) if sentence.says(_RENEWED) else rule


def _with_confirm(rule: FreezeRule, sentences: list[_Sentence]) -> FreezeRule:
    """Reads what a confirm needs from the sentences that speak of confirming."""
    for sentence in sentences:
        kinds = sentence.evidence()
        amounts = amounts_in(sentence.original)
        if EvidenceKind.FILE in kinds and amounts and sentence.says(_ABOVE):
            rule = replace(rule, confirm_police_report_above=min(amounts))
        kinds -= {EvidenceKind.FILE, EvidenceKind.APPROVAL}
        if kinds and not sentence.says(_NOT_NEEDED):
            merged = kinds | set(rule.confirm_evidence)
            ordered = tuple(kind for kind in EvidenceKind if kind in merged)
            rule = replace(rule, confirm_evidence=ordered)
    return rule


def _release_rule(
    document: SourceDocument, previous: Policy | None, sentences: list[_Sentence]
) -> ReleaseRule | None:
    """What a release needs now, or the old rule when the new document is silent about it."""
    stated = {kind for s in sentences if not s.says(_NOT_NEEDED) for kind in s.evidence()}
    before = previous.release_rule if previous else None
    kinds = tuple(kind for kind in EvidenceKind if kind in stated)
    if not kinds and before is None:
        return None
    return ReleaseRule(document.document_id, kinds or (before.evidence if before else ()))


def _night_channel(
    document: SourceDocument, previous: Policy | None, sentences: list[_Sentence]
) -> NightChannel | None:
    """Only a change of hours is read. Without hours, the night channel stays as it was."""
    before = previous.night_channel if previous else None
    if before is None and not re.search(r"\bNIGHT\b", document.body):
        return None
    for sentence in sentences:
        hours = [(int(h), int(m)) for h, m in _TIME.findall(sentence.plain)]
        if len(hours) == 2 and all(hour < 24 and minute < 60 for hour, minute in hours):
            (start, start_minute), (end, end_minute) = hours
            # "11:30 to 6:00" at a night desk means from the evening until the morning.
            start = start + 12 if 6 <= start < 12 else start
            return NightChannel(
                document.document_id, time(start, start_minute), time(end % 12, end_minute)
            )
    return replace(before, document_id=document.document_id) if before else None
