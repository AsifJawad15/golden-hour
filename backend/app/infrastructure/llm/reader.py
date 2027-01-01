"""`LlmReader` implements `application.ports.Reader`: everything we ask a language model.

Each method does the same four things: prepare the source text, ask the router, let
`checks` keep only what the source supports, and return a safe result when no model
answered. No method raises because of a model, and none of them acts on anything.
"""

from dataclasses import replace
from datetime import datetime

from app.application.ports import Answer, CallContext, FileFacts, Passage, StoryOpinion
from app.domain.city_calendar import days_around
from app.domain.models import Bank, Caller, CallerInfo, Claim, Language, StoryType
from app.infrastructure.llm import prompts
from app.infrastructure.llm.checks import (
    check_answer,
    check_claim,
    check_file,
    check_match,
    check_opinion,
)
from app.infrastructure.llm.pdf import looks_like_pdf, text_layer, typed_part
from app.infrastructure.llm.prompts import data_block
from app.infrastructure.llm.provider import ModelRequest
from app.infrastructure.llm.router import ModelRouter
from app.infrastructure.llm.rules import read_by_rules, read_file_by_rules
from app.infrastructure.llm.text import shorten
from app.observability.redaction import mask_phones

LONGEST_MESSAGE = 4_000  # characters; a real message is a few sentences
LONGEST_FILE = 12_000
LONGEST_PASSAGE = 1_800

_BANK_NAMES = {
    Bank.BCB: "Byte City Bank",
    Bank.DOEL: "Doel Wallet",
    Bank.NEON: "Neon Bank",
    Bank.OHB: "Old Harbour Bank",
    Bank.SKY: "Skyline Bank",
}
_ASKED_FOR = {
    CallerInfo.PAYMENT_PROOF: "proof of a payment",
    CallerInfo.POLICE_REPORT: "a police report",
    CallerInfo.SOURCE_OF_MONEY: "proof of where money came from",
}

_NO_ANSWER_IN_DOCUMENTS = {
    Language.ENGLISH: "Sorry, we could not find the answer to this in the bank's documents. "
    "Please ask your bank's help desk.",
    Language.BANGLISH: "Dukkhito, apnar proshner uttor bank er document e pai nai. Apnar bank er "
    "help desk e jogajog korun.",
    Language.BANGLA: "দুঃখিত, আপনার প্রশ্নের উত্তর ব্যাংকের নথিতে পাওয়া যায়নি। আপনার ব্যাংকের হেল্প ডেস্কে "
    "যোগাযোগ করুন।",
}
_SEE_DOCUMENT = {
    Language.ENGLISH: 'Sorry, we can\'t write a full answer right now. "{title}" deals with this. '
    "Your bank's help desk can tell you more.",
    Language.BANGLISH: 'Dukkhito, ei muhurte puro uttor dite parchi na. "{title}" e ei bishoye '
    "lekha ache. Bistarito jante apnar bank er help desk e jogajog korun.",
    Language.BANGLA: "দুঃখিত, এই মুহূর্তে পুরো উত্তর দিতে পারছি না। এ বিষয়ে “{title}” দেখুন। বিস্তারিত "
    "জানতে আপনার ব্যাংকের হেল্প ডেস্কে যোগাযোগ করুন।",
}


class LlmReader:
    """Reads messages, files and stories, and answers questions. Never decides anything."""

    def __init__(self, router: ModelRouter) -> None:
        """Everything about models, limits and costs is behind the router."""
        self._router = router

    @property
    def router(self) -> ModelRouter:
        """The model chain, shared with the reader of bank documents so limits are shared too."""
        return self._router

    @property
    def has_models(self) -> bool:
        """False when no key is set."""
        return self._router.has_models

    async def read_message(
        self, text: str, caller: Caller, transfer_ref: str | None, ctx: CallContext
    ) -> Claim:
        """Reads a first message, and equally a later answer such as "eta amar beton"."""
        text = mask_phones(text)[:LONGEST_MESSAGE]
        if not text.strip():
            return read_by_rules(text)
        attached = "yes" if transfer_ref else "no"
        request = ModelRequest(
            purpose="READ_MESSAGE",
            prompt_version=prompts.READ_MESSAGE_VERSION,
            system=prompts.READ_MESSAGE,
            user=f"The customer's name: {caller.name}. A transaction was picked in the app: "
            f"{attached}.\n{data_block('message', text)}",
            schema=prompts.READ_MESSAGE_SCHEMA,
        )
        answered = await self._router.ask(
            request, lambda data: check_claim(data, text, caller.name), ctx
        )
        if answered is None:
            return read_by_rules(text)
        return replace(answered.value, read_by=answered.model)

    async def read_file(
        self, pdf: bytes, asked_for: CallerInfo | None, ctx: CallContext
    ) -> FileFacts:
        """Sends the text if that is all the file says, and the whole PDF if a page is a scan."""
        if not looks_like_pdf(pdf):
            return _unreadable("The file is not a PDF that can be opened.")
        layer = await text_layer(pdf)
        source = mask_phones(layer)[:LONGEST_FILE] if layer else None
        wanted = _ASKED_FOR.get(asked_for, "nothing in particular") if asked_for else "nothing"
        request = ModelRequest(
            purpose="READ_FILE",
            prompt_version=prompts.READ_FILE_VERSION,
            system=prompts.READ_FILE,
            user=f"The customer was asked for: {wanted}.\n"
            + (data_block("file", source) if source else "The file is attached as a PDF."),
            schema=prompts.READ_FILE_SCHEMA,
            pdf=None if source else pdf,
            max_output_tokens=3_000,
        )
        answered = await self._router.ask(request, lambda data: check_file(data, source), ctx)
        if answered is not None:
            return replace(answered.value, read_by=answered.model)
        if typed := source or await typed_part(pdf):
            return read_file_by_rules(mask_phones(typed)[:LONGEST_FILE])
        return _unreadable("The file is a picture, and no model was available to read it.")

    async def judge_story(
        self, statements: list[str], records: list[str], ctx: CallContext
    ) -> StoryOpinion:
        """Worth at most 15 points, and nothing at all when it names no fact it rests on."""
        if not statements:
            return StoryOpinion(StoryType.UNKNOWN, 0, "The caller has not told the story yet.")
        statements = [mask_phones(text) for text in statements]
        request = ModelRequest(
            purpose="JUDGE_STORY",
            prompt_version=prompts.JUDGE_STORY_VERSION,
            system=prompts.JUDGE_STORY,
            user="\n".join(
                [
                    data_block("statements", _labelled("S", statements)),
                    data_block("records", _labelled("R", records) or "none"),
                ]
            ),
            schema=prompts.JUDGE_STORY_SCHEMA,
        )
        answered = await self._router.ask(
            request, lambda data: check_opinion(data, statements, records), ctx
        )
        if answered is None:
            return StoryOpinion(
                StoryType.UNKNOWN, 0, "No model was available, so the story adds no points."
            )
        return replace(answered.value, judged_by=answered.model)

    async def same_matter(self, report: str, known: list[str], ctx: CallContext) -> int | None:
        """Compares a report with known thefts. Without a model we never guess: None."""
        if not known:
            return None
        request = ModelRequest(
            purpose="SAME_MATTER",
            prompt_version=prompts.SAME_MATTER_VERSION,
            system=prompts.SAME_MATTER,
            user="\n".join(
                [
                    data_block("report", mask_phones(report)[:LONGEST_MESSAGE]),
                    data_block("known", _labelled("T", [mask_phones(text) for text in known])),
                ]
            ),
            schema=prompts.SAME_MATTER_SCHEMA,
            max_output_tokens=256,
        )
        answered = await self._router.ask(request, lambda data: check_match(data, len(known)), ctx)
        return answered.value if answered else None

    async def answer_question(
        self,
        question: str,
        language: Language,
        bank: Bank,
        today: datetime,
        passages: list[Passage],
        own_account_facts: list[str],
        ctx: CallContext,
    ) -> Answer:
        """Answers from the passages and the caller's own facts, or says honestly that it can't."""
        if not passages and not own_account_facts:
            return Answer(_NO_ANSWER_IN_DOCUMENTS[language], (), answered=False)
        question = mask_phones(question)[:LONGEST_MESSAGE]
        date = f"{today:%A, %d %B %Y, %H:%M}"
        calendar = days_around(today)
        request = ModelRequest(
            purpose="ANSWER",
            prompt_version=prompts.ANSWER_VERSION,
            system=prompts.ANSWER.format(language=prompts.ANSWER_LANGUAGES[language]),
            user="\n".join(
                [
                    f"The customer's bank: {_BANK_NAMES[bank]}. Now: {date}.",
                    f"Calendar:\n{calendar}",
                    *(_passage_block(passage) for passage in passages),
                    data_block("account facts", "\n".join(own_account_facts) or "none"),
                    data_block("question", question),
                ]
            ),
            schema=prompts.ANSWER_SCHEMA,
        )
        answered = await self._router.ask(
            request,
            lambda data: check_answer(
                data, question, language, f"{date} {calendar}", passages, own_account_facts
            ),
            ctx,
        )
        if answered is not None:
            return answered.value
        if not passages:
            return Answer(_NO_ANSWER_IN_DOCUMENTS[language], (), answered=False)
        best = passages[0]
        text = _SEE_DOCUMENT[language].format(title=best.title)
        return Answer(text, (best.source_id,), answered=False)


def _labelled(letter: str, sentences: list[str]) -> str:
    """Numbers the sentences, so the model can point at the ones it relied on."""
    return "\n".join(f"{letter}{n}: {text}" for n, text in enumerate(sentences, start=1))


def _passage_block(passage: Passage) -> str:
    """One passage with its id, and whether it is a current notice or a document."""
    kind = "current notice" if passage.is_notice else "document"
    text = f"Title: {passage.title}\n{passage.text[:LONGEST_PASSAGE]}"
    return f"Passage id: {passage.source_id} ({kind})\n{data_block('passage', text)}"


def _unreadable(why: str) -> FileFacts:
    """The safe result for a file nobody could read. It claims nothing."""
    return FileFacts(kind="OTHER", readable=False, summary=shorten(why, 200))
