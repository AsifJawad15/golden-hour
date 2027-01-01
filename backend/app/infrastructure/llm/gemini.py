"""Gemini over plain HTTP: JSON answers that follow a schema, and PDFs sent inline.

No SDK, because we need one request and full control of its timeout. Field names follow
https://aistudio.google.com/api-reference/generate-content (read on 1 January 2027).
"""

import base64
from typing import Any

import httpx

from app.infrastructure.llm.provider import (
    Failure,
    ModelError,
    ModelReply,
    ModelRequest,
    post_json,
)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"


class GeminiModel:
    """One Gemini model. Reads text and PDFs."""

    reads_pdf = True

    def __init__(
        self, http: httpx.AsyncClient, api_key: str, name: str, *, url: str = GEMINI_URL
    ) -> None:
        """The HTTP client is shared, so connections are reused."""
        self.name = name
        self._http = http
        self._endpoint = f"{url}/models/{name}:generateContent"
        self._headers = {"x-goog-api-key": api_key}  # never in the URL, which gets logged

    async def generate(self, request: ModelRequest, seconds: float) -> ModelReply:
        """Sends one request. Raises `ModelError` when no usable answer comes back."""
        response = await post_json(
            self._http, self._endpoint, self._headers, gemini_body(request), seconds
        )
        return _reply(response)


def gemini_body(request: ModelRequest) -> dict[str, Any]:
    """Our request in Gemini's words."""
    parts: list[dict[str, Any]] = [{"text": request.user}]
    if request.pdf is not None:
        data = base64.b64encode(request.pdf).decode("ascii")
        parts.insert(0, {"inlineData": {"mimeType": "application/pdf", "data": data}})
    return {
        "systemInstruction": {"parts": [{"text": request.system}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": request.schema,
            # Newer models ignore it, older ones read the same message the same way twice.
            "temperature": 0,
            "maxOutputTokens": request.max_output_tokens,
            # The lowest level these models offer; there is no "off".
            "thinkingConfig": {"thinkingLevel": "MINIMAL"},
        },
    }


def _reply(response: httpx.Response) -> ModelReply:
    """The answer's text and token counts. An answer that was cut off is an error."""
    try:
        body = response.json()
    except ValueError as error:
        raise ModelError(Failure.UNUSABLE, "NOT_JSON") from error
    usage = body.get("usageMetadata") or {}
    tokens = {
        "input_tokens": usage.get("promptTokenCount") or 0,
        "output_tokens": (usage.get("candidatesTokenCount") or 0)
        + (usage.get("thoughtsTokenCount") or 0),
    }
    candidate = (body.get("candidates") or [{}])[0]
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
    finish = candidate.get("finishReason", "NO_CANDIDATE")
    if finish != "STOP" or not text:
        raise ModelError(Failure.UNUSABLE, f"FINISH_{finish}", **tokens)
    return ModelReply(text=text, **tokens)
