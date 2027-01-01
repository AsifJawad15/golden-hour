"""Stand-ins for the language models and the cost recorder."""

import json
from collections.abc import Callable
from typing import Any

import httpx

from app.infrastructure.llm.gemini import GeminiModel
from app.infrastructure.llm.recorder import MemoryRecorder
from app.infrastructure.llm.router import ModelRouter

Handler = Callable[[httpx.Request], httpx.Response]


def gemini_answer(
    answer: dict[str, Any] | str, *, finish: str = "STOP", thinking: int = 0
) -> httpx.Response:
    text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}],
            "usageMetadata": {
                "promptTokenCount": 1000,
                "candidatesTokenCount": 100,
                "thoughtsTokenCount": thinking,
            },
        },
    )


class FakeGemini:
    """Two Gemini models behind a fake server. `answers` maps a model to its responses.

    A model with no answers left replies with its last one. The requests are kept, so a
    test can look at exactly what was sent.
    """

    def __init__(self, **answers: list[httpx.Response | Exception]) -> None:
        self._answers = {"first": [], "second": []} | answers
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.recorder = MemoryRecorder()

    def router(self, **options: Any) -> ModelRouter:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))
        models = [GeminiModel(http, "test-key", name) for name in ("first", "second")]
        return ModelRouter(models, self.recorder, **options)

    def sent(self, number: int = 0) -> str:
        return json.dumps(self.requests[number][1], ensure_ascii=False)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        name = "first" if "/first:" in str(request.url) else "second"
        self.requests.append((name, json.loads(request.content)))
        answers = self._answers[name]
        if not answers:
            return httpx.Response(503)
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def no_models() -> ModelRouter:
    return ModelRouter([], MemoryRecorder())


def claim_answer(**changes: Any) -> dict[str, Any]:
    """What a model returns for a plain theft report."""
    return {
        "intent": "THEFT_REPORT",
        "story": "UNAUTHORIZED",
        "confidence": 0.9,
        "summary": "The customer says money left the account without permission.",
        "transfer_refs": [],
        "account_ids": [],
        "amounts": [],
        "claimed_time": None,
        "recipient": None,
        "people": [],
        "several_payments": False,
        "money_source": None,
        "on_behalf_of_other": False,
        "search_terms": [],
        "warnings": [],
    } | changes
