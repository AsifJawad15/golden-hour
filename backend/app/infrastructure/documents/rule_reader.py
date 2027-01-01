"""Reads freeze rules out of a bank document with a language model.

The model gets one document and returns rules with quotes. `rule_checks` proves them. If
something does not hold, the model gets one more try with the list of problems. Whatever
still has problems after that is reported as not verified, and the caller must not use it.
"""

import json
from dataclasses import dataclass

from app.application.ports import CallContext
from app.domain.models import Policy
from app.infrastructure.documents.policy_json import policy_to_json
from app.infrastructure.documents.rule_checks import CheckedRules, check_rules
from app.infrastructure.documents.source import SourceDocument
from app.infrastructure.llm import prompts
from app.infrastructure.llm.prompts import data_block
from app.infrastructure.llm.provider import ModelRequest
from app.infrastructure.llm.router import ModelRouter

LONGEST_DOCUMENT = 20_000
_LOOKS_EMPTY = (
    "You found no rule, but the document names a freeze and the evidence or basis for it. "
    "Look again."
)


@dataclass(frozen=True, slots=True)
class RuleReading:
    """What a model read in one document, and what was wrong with it."""

    policy: Policy | None  # None = no model answered
    problems: tuple[str, ...] = ()
    read_by: str | None = None

    @property
    def is_verified(self) -> bool:
        """True when there is a policy and every part of it is proven."""
        return self.policy is not None and not self.problems


class RuleReader:
    """Asks a model for the rules in a document and has them proven."""

    def __init__(self, router: ModelRouter) -> None:
        """Uses the same queue of models as the message reader."""
        self._router = router

    async def read(
        self, document: SourceDocument, previous: Policy | None, ctx: CallContext
    ) -> RuleReading:
        """Reads the rules, with a second try that lists the problems of the first."""
        reading = await self._ask(document, previous, (), ctx)
        if reading.policy is None or reading.is_verified:
            return reading
        second = await self._ask(document, previous, reading.problems, ctx)
        return second if second.policy is not None else reading

    async def transcribe(self, pdf: bytes, ctx: CallContext) -> str | None:
        """The text of a scanned document, or None when no model could read it."""
        request = ModelRequest(
            purpose="READ_RULE",
            prompt_version=prompts.TRANSCRIBE_VERSION,
            system=prompts.TRANSCRIBE,
            user="The document is attached as a PDF.",
            schema=prompts.TRANSCRIBE_SCHEMA,
            pdf=pdf,
            max_output_tokens=8_000,
        )
        answered = await self._router.ask(request, lambda data: str(data["text"]).strip(), ctx)
        return answered.value if answered and answered.value else None

    async def _ask(
        self,
        document: SourceDocument,
        previous: Policy | None,
        problems: tuple[str, ...],
        ctx: CallContext,
    ) -> RuleReading:
        """One try. `problems` holds what was wrong with the try before."""
        request = ModelRequest(
            purpose="READ_RULE",
            prompt_version=prompts.READ_RULE_VERSION,
            system=prompts.READ_RULE,
            user=_question(document, previous, problems),
            schema=prompts.READ_RULE_SCHEMA,
            max_output_tokens=3_000,
        )

        def check(data: dict) -> CheckedRules:
            """Gives the checks the document and the old rule."""
            return check_rules(data, document, previous)

        answered = await self._router.ask(request, check, ctx)
        if answered is None:
            return RuleReading(None)
        found = answered.value
        left = found.problems
        if not found.policy.has_rules and previous and previous.has_rules:
            left = (*left, _LOOKS_EMPTY)  # a document that replaces a rule rarely has none
        return RuleReading(found.policy, left, answered.model)


def _question(document: SourceDocument, previous: Policy | None, problems: tuple[str, ...]) -> str:
    """The document, the rule it replaces, and what to correct, as one text."""
    lines = [
        f"Document id: {document.document_id}. In force from {document.effective}.",
        data_block("document", f"{document.title}\n\n{document.body[:LONGEST_DOCUMENT]}"),
    ]
    if previous:
        rules = {
            key: value
            for key, value in policy_to_json(previous).items()
            if key in ("freeze_rules", "release_rule", "night_channel")
        }
        lines.append(f"The previous rule, in {previous.document_id}:")
        lines.append(data_block("previous rule", json.dumps(rules, ensure_ascii=False)))
    if problems:
        lines.append("Your last answer had these problems. Correct them:")
        lines += [f"- {problem}" for problem in problems]
    return "\n".join(lines)
