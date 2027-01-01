"""Groq as a text-only fallback for when every Gemini model is out of quota.

It is used only when GROQ_API_KEY is set. Its JSON mode promises valid JSON but not our
schema, so the schema goes into the instructions and our own checks do the rest.
API: https://console.groq.com/docs/api-reference (OpenAI-compatible chat completions).
"""

import json
from typing import Any

import httpx

from app.infrastructure.llm.provider import (
    Failure,
    ModelError,
    ModelReply,
    ModelRequest,
    post_json,
)

GROQ_URL = "https://api.groq.com/openai/v1"
GROQ_MODEL = "openai/gpt-oss-120b"  # the larger one: small models are weak in Bangla


class GroqModel:
    """One model at Groq. Reads text only."""

    reads_pdf = False

    def __init__(
        self,
        http: httpx.AsyncClient,
        api_key: str,
        name: str = GROQ_MODEL,
        *,
        url: str = GROQ_URL,
    ) -> None:
        """The HTTP client is shared, so connections are reused."""
        self.name = name
        self._http = http
        self._endpoint = f"{url}/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"}

    async def generate(self, request: ModelRequest, seconds: float) -> ModelReply:
        """Sends one request. Raises `ModelError` when no usable answer comes back."""
        response = await post_json(
            self._http, self._endpoint, self._headers, self._body(request), seconds
        )
        return _reply(response)

    def _body(self, request: ModelRequest) -> dict[str, Any]:
        """Our request in the words of the chat completions API."""
        schema = json.dumps(request.schema, ensure_ascii=False)
        system = f"{request.system}\n\nAnswer with one JSON object that fits this schema:\n{schema}"
        return {
            "model": self.name,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": request.user},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
            "reasoning_effort": "low",
            # This model always thinks a little, and its thinking counts against the limit.
            "max_completion_tokens": request.max_output_tokens + 1_024,
        }


def _reply(response: httpx.Response) -> ModelReply:
    """The answer's text and token counts. An answer that was cut off is an error."""
    try:
        body = response.json()
        choice = body["choices"][0]
        text = choice["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise ModelError(Failure.UNUSABLE, "UNKNOWN_SHAPE") from error
    usage = body.get("usage") or {}
    tokens = {
        "input_tokens": usage.get("prompt_tokens") or 0,
        "output_tokens": usage.get("completion_tokens") or 0,  # reasoning included
    }
    if choice.get("finish_reason") != "stop" or not text:
        raise ModelError(Failure.UNUSABLE, f"FINISH_{choice.get('finish_reason')}", **tokens)
    return ModelReply(text=text, **tokens)
