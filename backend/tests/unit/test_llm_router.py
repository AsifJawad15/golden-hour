"""The model chain: who is asked, when we move on, and what is written down."""

import asyncio
from decimal import Decimal

import httpx
import pytest

from app.application.ports import CallContext
from app.infrastructure.llm.gemini import GeminiModel, gemini_body
from app.infrastructure.llm.groq import GroqModel
from app.infrastructure.llm.limiter import MinuteLimiter
from app.infrastructure.llm.pricing import cost_usd
from app.infrastructure.llm.provider import ModelRequest
from app.infrastructure.llm.recorder import MemoryRecorder
from app.infrastructure.llm.router import ModelRouter, UnusableAnswer
from tests.llm.fakes import FakeGemini, gemini_answer, no_models

ASK = ModelRequest("READ_MESSAGE", "test-1", "Read.", "text", {"type": "object"})
ANY = CallContext()


def accept(data: dict) -> dict:
    return data


async def test_first_model_answers_and_the_call_is_recorded() -> None:
    fake = FakeGemini(first=[gemini_answer({"ok": 1}, thinking=20)])
    answered = await fake.router().ask(ASK, accept, ANY)
    assert answered and answered.value == {"ok": 1} and answered.model == "first"
    (call,) = fake.recorder.calls
    assert (call.input_tokens, call.output_tokens, call.error) == (1000, 120, None)


@pytest.mark.parametrize(
    ("trouble", "recorded"),
    [
        (httpx.Response(429), "RATE_LIMITED 429"),
        (httpx.Response(503), "SERVER_ERROR 503"),
        (httpx.Response(400), "REFUSED 400"),
        (httpx.ReadTimeout("slow"), "TIMEOUT"),
        (gemini_answer("{not json"), "UNUSABLE MALFORMED_JSON"),
        (gemini_answer("[1]"), "UNUSABLE NOT_AN_OBJECT"),
        (gemini_answer({"ok": 1}, finish="MAX_TOKENS"), "UNUSABLE FINISH_MAX_TOKENS"),
    ],
)
async def test_any_trouble_moves_on_to_the_next_model(trouble, recorded: str) -> None:
    fake = FakeGemini(first=[trouble], second=[gemini_answer({"ok": 2})])
    answered = await fake.router().ask(ASK, accept, ANY)
    assert answered and answered.model == "second"
    assert [call.error for call in fake.recorder.calls] == [recorded, None]


async def test_an_answer_that_fails_our_checks_moves_on() -> None:
    def only_two(data: dict) -> dict:
        if data["ok"] != 2:
            raise UnusableAnswer("WRONG")
        return data

    fake = FakeGemini(first=[gemini_answer({"ok": 1})], second=[gemini_answer({"ok": 2})])
    answered = await fake.router().ask(ASK, only_two, ANY)
    assert answered and answered.model == "second"
    assert fake.recorder.calls[0].output_tokens == 100  # a useless answer is still paid for


async def test_a_check_that_trips_over_an_odd_shape_does_not_break_the_caller() -> None:
    fake = FakeGemini(first=[gemini_answer({})], second=[gemini_answer({})])
    assert await fake.router().ask(ASK, lambda data: data["missing"], ANY) is None


async def test_a_rate_limited_model_rests_and_is_not_asked_again_at_once() -> None:
    fake = FakeGemini(first=[httpx.Response(429)], second=[gemini_answer({"ok": 2})])
    router = fake.router()
    await router.ask(ASK, accept, ANY)
    await router.ask(ASK, accept, ANY)
    assert [name for name, _ in fake.requests] == ["first", "second", "second"]


async def test_a_short_rest_is_waited_out_when_every_model_is_busy() -> None:
    busy = httpx.Response(429, headers={"retry-after": "0.05"})
    fake = FakeGemini(first=[busy, gemini_answer({"ok": 1})], second=[httpx.Response(429)])
    answered = await fake.router(total_seconds=4).ask(ASK, accept, ANY)
    assert answered and answered.model == "first"


async def test_all_models_down_gives_none_quickly() -> None:
    fake = FakeGemini(first=[httpx.Response(500)], second=[httpx.Response(500)])
    async with asyncio.timeout(2):
        assert await fake.router(total_seconds=3).ask(ASK, accept, ANY) is None


async def test_a_caller_in_a_hurry_gets_an_early_no() -> None:
    """A theft with a named payment can start by key words, so it must not wait for a rest."""
    busy = httpx.Response(429, headers={"retry-after": "3"})
    fake = FakeGemini(first=[busy, gemini_answer({"ok": 1})], second=[busy])
    async with asyncio.timeout(1):
        assert await fake.router(total_seconds=30).ask(ASK, accept, CallContext(patience=2)) is None


async def test_the_health_page_can_show_which_models_rest() -> None:
    busy = httpx.Response(429, headers={"retry-after": "9"})
    router = FakeGemini(first=[busy], second=[gemini_answer({"ok": 2})]).router()
    await router.ask(ASK, accept, ANY)
    resting = router.resting()
    assert 8 < resting["first"] <= 9 and resting["second"] == 0


async def test_no_keys_means_no_models_and_no_error() -> None:
    assert await no_models().ask(ASK, accept, ANY) is None


async def test_a_model_that_cannot_read_pdf_is_passed_over() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not be asked")

    http = httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    router = ModelRouter([GroqModel(http, "key")], MemoryRecorder())
    request = ModelRequest("READ_FILE", "test-1", "Read.", "text", {}, pdf=b"%PDF-")
    assert await router.ask(request, accept, ANY) is None


async def test_the_key_travels_in_a_header_and_never_in_the_url() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return gemini_answer({"ok": 1})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    await GeminiModel(http, "secret-key", "a-model").generate(ASK, 5)
    assert seen[0].headers["x-goog-api-key"] == "secret-key"
    assert "secret-key" not in str(seen[0].url)


def test_a_pdf_is_sent_inline_before_the_question() -> None:
    body = gemini_body(ModelRequest("READ_FILE", "1", "Read.", "what?", {}, pdf=b"%PDF-1"))
    file, question = body["contents"][0]["parts"]
    assert file["inlineData"] == {"mimeType": "application/pdf", "data": "JVBERi0x"}
    assert question == {"text": "what?"}


async def test_groq_gets_the_schema_in_words_and_json_mode() -> None:
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        choice = {"message": {"content": '{"ok": 3}'}, "finish_reason": "stop"}
        usage = {"prompt_tokens": 10, "completion_tokens": 5}
        return httpx.Response(200, json={"choices": [choice], "usage": usage})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    recorder = MemoryRecorder()
    request = ModelRequest("ANSWER", "1", "Read.", "text", {"type": "object", "title": "Marker"})
    answered = await ModelRouter([GroqModel(http, "key")], recorder).ask(request, accept, ANY)
    assert answered and answered.value == {"ok": 3}
    body = sent[0].content.decode()
    assert "json_object" in body and "Marker" in body
    assert recorder.calls[0].input_tokens == 10


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_questions_leave_places_free_for_thefts() -> None:
    limiter = MinuteLimiter(10, Clock())
    questions = [await limiter.enter(urgent=False, patience=0) for _ in range(10)]
    thefts = [await limiter.enter(urgent=True, patience=0) for _ in range(3)]
    assert questions.count(True) == 8
    assert thefts == [True, True, False]


async def test_places_come_back_after_a_minute() -> None:
    clock = Clock()
    limiter = MinuteLimiter(1, clock)
    assert await limiter.enter(urgent=True, patience=0)
    assert not await limiter.enter(urgent=True, patience=3)
    clock.now += 61
    assert await limiter.enter(urgent=True, patience=0)


def test_cost_is_the_list_price() -> None:
    assert cost_usd("gemini-3.5-flash-lite", 1_000_000, 100_000) == Decimal("0.55")
    assert cost_usd("gemini-3.1-flash-lite", 2_000, 1_000) == Decimal("0.002")
    assert cost_usd("unheard-of", 1_000, 1_000) == 0
