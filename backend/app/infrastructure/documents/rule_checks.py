"""Builds a `Policy` from extracted rules, and proves every part of it from the document.

A rule decides whether a bank accepts a freeze, so a guess is worse than no rule. Each rule
must bring quotes that stand word for word in the document; each number, each kind of
evidence and each time must stand in those quotes. The same checks run on what a model
extracted and on what the team wrote down by hand.

The input has the shape of `prompts.READ_RULE_SCHEMA`. What does not hold is returned as
`problems`, in words the model can use to correct itself.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import time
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
from app.infrastructure.documents.source import SourceDocument
from app.infrastructure.llm.amounts import minutes_in, numbers_in
from app.infrastructure.llm.text import contains, plain, shorten

LARGEST_AMOUNT = 100_000_000
LONGEST_MINUTES = 7 * 24 * 60

EVIDENCE_WORDS: dict[EvidenceKind, re.Pattern[str]] = {
    EvidenceKind.TRACE: re.compile(r"\btrace\b|ট্রেস|transaction id"),
    EvidenceKind.ACCOUNT_CHECK: re.compile(
        r"account check|check of the (?:\w+ )?account|(?:অ্যাকাউন্ট|একাউন্ট|হিসাব) (?:চেক|যাচাই)"
    ),
    EvidenceKind.STATEMENT: re.compile(r"\bstatement|বক্তব্য|জবানবন্দি"),
    EvidenceKind.APPROVAL: re.compile(r"\bapprov|অনুমোদন"),
    EvidenceKind.FILE: re.compile(r"police report|\bgd\b|জিডি|\bletter\b|\bproof\b|\bfile\b|ফাইল"),
}
_ACCOUNT_TYPE_WORDS = {
    "STUDENT": "student|ছাত্র|শিক্ষার্থী",
    "SALARY": "salary|বেতন",
    "PERSONAL": "personal|ব্যক্তিগত",
    "BUSINESS": "business|ব্যবসা",
    "AGENT": "agent|এজেন্ট",
}
_CLOCK = re.compile(r"(?<!\d)(\d{1,2})(?::(\d{2}))?(?!\d)")


@dataclass(frozen=True, slots=True)
class CheckedRules:
    """The policy as extracted, and everything about it that could not be proven."""

    policy: Policy
    problems: tuple[str, ...]  # empty = every part is proven


def check_rules(
    data: dict[str, Any], document: SourceDocument, previous: Policy | None = None
) -> CheckedRules:
    """`previous` is the withdrawn rule: a value that "stays as before" is proven by it."""
    check = _Check(document, previous)
    rules = tuple(check.freeze_rule(rule) for rule in data.get("freeze_rules") or [])
    if len({rule.kind for rule in rules}) < len(rules):
        check.problems.append("Give one freeze rule for each kind, not several.")
    release, night = data.get("release_rule"), data.get("night_channel")
    policy = replace(
        empty_policy(document),
        freeze_rules=rules,
        release_rule=check.release_rule(release) if release else None,
        night_channel=check.night_channel(night) if night else None,
        usual_activity=tuple(check.activity(row) for row in data.get("usual_activity") or []),
        quotes=tuple(dict.fromkeys(check.quotes)),
    )
    return CheckedRules(policy, tuple(dict.fromkeys(check.problems)))


def empty_policy(document: SourceDocument) -> Policy:
    """A policy with the document's own data and no rules yet."""
    return Policy(
        document_id=document.document_id,
        issuer=document.issuer,
        title=document.title,
        issued=document.issued,
        effective=document.effective,
        is_circular=document.is_circular,
        replaces=document.replaces,
    )


class _Check:
    """Collects proven quotes and problems while the parts of one policy are built."""

    def __init__(self, document: SourceDocument, previous: Policy | None) -> None:
        """Remembers the document, and the old rules by kind."""
        self.quotes: list[str] = []
        self.problems: list[str] = []
        self._document = document
        self._previous = {rule.kind: rule for rule in previous.freeze_rules} if previous else {}

    def freeze_rule(self, data: dict[str, Any]) -> FreezeRule:
        """One freeze rule, with every part held against its quotes."""
        kind = FreezeKind(data["kind"])
        quoted = self._proven(data["quotes"])
        before = self._previous.get(kind)
        evidence = _kinds(data["evidence"])
        confirm = _kinds(data["confirm_evidence"])
        report_above = data["police_report_above"]
        confirm_report_above = data["confirm_police_report_above"]

        # "A police report, whatever the amount" can be said in two ways. We keep one.
        if EvidenceKind.FILE in evidence and report_above is None:
            report_above = 0
        if EvidenceKind.FILE in confirm and confirm_report_above is None:
            confirm_report_above = 0
        paper = {EvidenceKind.FILE, EvidenceKind.APPROVAL}  # expressed by the amounts above

        rule = FreezeRule(
            basis=self._basis(data["basis"]),
            kind=kind,
            evidence=tuple(item for item in evidence if item not in paper),
            max_per_request=data["max_per_request"],
            police_report_above=report_above,
            approval_above=data["approval_above"],
            one_request_per_account=data["one_request_per_account"] is True,
            lasts_minutes=data["lasts_minutes"] if kind is FreezeKind.TEMPORARY else None,
            renewable=data["renewable"] is True and kind is FreezeKind.TEMPORARY,
            confirm_evidence=tuple(item for item in confirm if item not in paper),
            confirm_police_report_above=confirm_report_above,
        )
        self._check_evidence((*rule.evidence, *rule.confirm_evidence), quoted, before)
        self._check_amounts(rule, quoted, before)
        if not rule.evidence:
            self.problems.append("A freeze rule must say which evidence every request needs.")
        if kind is FreezeKind.TEMPORARY:
            self._check_minutes(rule, quoted, before)
        return rule

    def release_rule(self, data: dict[str, Any]) -> ReleaseRule:
        """What lifting a freeze needs."""
        quoted = self._proven(data["quotes"])
        evidence = _kinds(data["evidence"])
        self._check_evidence(evidence, quoted, None)
        return ReleaseRule(basis=self._document.document_id, evidence=evidence)

    def night_channel(self, data: dict[str, Any]) -> NightChannel:
        """The hours in which requests must go to the night desk."""
        quoted = plain(" ".join(self._proven(data["quotes"])))
        start, end = time.fromisoformat(data["start"]), time.fromisoformat(data["end"])
        if not re.search(r"\bnight\b", quoted):
            self.problems.append("No quote names the channel NIGHT.")
        for moment in (start, end):
            if not _states_time(quoted, moment):
                self.problems.append(f"The time {moment:%H:%M} stands in no quote.")
        if 6 < start.hour < 18:
            self.problems.append("The night channel cannot start in the daytime. Use 24 hours.")
        return NightChannel(self._document.document_id, start, end)

    def activity(self, data: dict[str, Any]) -> UsualActivity:
        """A table row is its own proof: one line with the type and both figures."""
        row = UsualActivity(data["account_type"], data["monthly_in"], data["largest_payment"])
        figures = {value for value in (row.monthly_in, row.largest_payment) if value is not None}
        words = re.compile(_ACCOUNT_TYPE_WORDS[row.account_type])
        for line in self._document.body.splitlines():
            if words.search(plain(line)) and figures <= numbers_in(line):
                if figures:
                    self.quotes.append(shorten(line, 300))
                return row
        self.problems.append(f"No table row has these figures for {row.account_type}.")
        return row

    # --- Proof ------------------------------------------------------------------------

    def _proven(self, quotes: Sequence[str]) -> list[str]:
        """The quotes that stand word for word in the document. The others become problems."""
        found = [quote for quote in quotes if contains(self._document.body, quote)]
        for quote in quotes:
            if quote not in found:
                self.problems.append(f'Not word for word in the document: "{shorten(quote, 120)}"')
        if not found:
            self.problems.append("A rule needs at least one quote from the document.")
        self.quotes += [" ".join(quote.split()) for quote in found]
        return found

    def _basis(self, basis: str) -> str:
        """The id to cite must be this document or one that it names."""
        basis = basis.strip()
        if basis != self._document.document_id and not contains(self._document.body, basis):
            self.problems.append(f"The basis {shorten(basis, 20)} is not named in the document.")
        return basis

    def _check_evidence(
        self, kinds: Sequence[EvidenceKind], quoted: list[str], before: FreezeRule | None
    ) -> None:
        """Each kind of evidence needs a quote that asks for it, or the old rule."""
        text = plain(" ".join(quoted))
        kept = {*before.evidence, *before.confirm_evidence} if before else set()
        for kind in dict.fromkeys(kinds):
            if kind not in kept and not EVIDENCE_WORDS[kind].search(text):
                self.problems.append(f"No quote asks for the evidence {kind}.")

    def _check_amounts(
        self, rule: FreezeRule, quoted: list[str], before: FreezeRule | None
    ) -> None:
        """Each limit needs a quote that states it, or the same limit in the old rule."""
        stated = numbers_in(" \n ".join(quoted))
        for name in (
            "max_per_request",
            "police_report_above",
            "approval_above",
            "confirm_police_report_above",
        ):
            value = getattr(rule, name)
            if not value or (before and value == getattr(before, name)):  # 0 means "always"
                continue
            if value not in stated or not 0 < value <= LARGEST_AMOUNT:
                self.problems.append(f"{name} is {value}, which stands in no quote.")

    def _check_minutes(
        self, rule: FreezeRule, quoted: list[str], before: FreezeRule | None
    ) -> None:
        """A temporary freeze needs a stated length of time."""
        minutes = rule.lasts_minutes
        if before and minutes == before.lasts_minutes:
            return
        if minutes not in minutes_in(" \n ".join(quoted)) or not 0 < minutes <= LONGEST_MINUTES:
            self.problems.append(f"lasts_minutes is {minutes}, which stands in no quote.")


def _kinds(names: Sequence[str]) -> tuple[EvidenceKind, ...]:
    """Always in the same order, so two readings of one document can be compared."""
    return tuple(kind for kind in EvidenceKind if kind in names)


def _states_time(text: str, moment: time) -> bool:
    """11:30 in a sentence about the night proves 23:30; "6" proves 6:00."""
    return any(
        int(hour) % 12 == moment.hour % 12 and int(minute or 0) == moment.minute
        for hour, minute in _CLOCK.findall(text)
    )
