"""What the router knows about a language model: one request, one reply, five ways to fail.

Gemini and Groq differ in every detail of their APIs. Nothing outside their two modules
sees those details, so adding or removing a provider touches one file.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

import httpx


@dataclass(frozen=True, slots=True)
class ModelRequest:
    """One question to a model, in our own words."""

    purpose: str  # READ_MESSAGE | READ_FILE | JUDGE_STORY | SAME_MATTER | ANSWER | READ_RULE
    prompt_version: str
    system: str  # our instructions
    user: str  # the data, with untrusted parts marked
    schema: dict[str, Any]  # JSON Schema of the answer
    pdf: bytes | None = None
    max_output_tokens: int = 1_024


@dataclass(frozen=True, slots=True)
class ModelReply:
    """One answer, with the tokens it used."""

    text: str
    input_tokens: int
    output_tokens: int  # thinking included, because it is billed as output


class Failure(StrEnum):
    """Why a call gave nothing. The router decides by this what to do next."""

    RATE_LIMITED = "RATE_LIMITED"
    SERVER_ERROR = "SERVER_ERROR"
    TIMEOUT = "TIMEOUT"
    REFUSED = "REFUSED"  # our request or key is wrong: asking again will not help
    UNUSABLE = "UNUSABLE"  # an answer came, but it is empty, cut off, or fails our checks


class ModelError(Exception):
    """`detail` is a short code of ours, never the provider's text, which may quote a caller."""

    def __init__(
        self,
        failure: Failure,
        detail: str = "",
        *,
        retry_after: float | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> None:
        """Tokens are kept, because a useless answer is billed too."""
        super().__init__(f"{failure} {detail}".strip())
        self.failure = failure
        self.retry_after = retry_after
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


class LanguageModel(Protocol):
    """What every provider must offer."""

    name: str
    reads_pdf: bool

    async def generate(self, request: ModelRequest, seconds: float) -> ModelReply:
        """Answers one request within `seconds`, or raises `ModelError`."""
        ...


async def post_json(
    http: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    seconds: float,
) -> httpx.Response:
    """Sends the request and turns transport and status errors into a `ModelError`."""
    try:
        response = await http.post(url, headers=headers, json=body, timeout=seconds)
    except httpx.TimeoutException as error:
        raise ModelError(Failure.TIMEOUT) from error
    except httpx.HTTPError as error:
        raise ModelError(Failure.SERVER_ERROR, type(error).__name__) from error
    status = response.status_code
    if status == httpx.codes.TOO_MANY_REQUESTS:
        raise ModelError(Failure.RATE_LIMITED, "429", retry_after=_retry_after(response))
    if status >= 500:
        raise ModelError(Failure.SERVER_ERROR, str(status))
    if status >= 400:
        raise ModelError(Failure.REFUSED, str(status))
    return response


def _retry_after(response: httpx.Response) -> float | None:
    """Seconds to wait, from the header (Groq) or from the error's RetryInfo (Google)."""
    wait = response.headers.get("retry-after")
    if wait is None:
        try:
            details = response.json()["error"].get("details", [])
            wait = next(str(d["retryDelay"]).rstrip("s") for d in details if "retryDelay" in d)
        except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
            return None
    try:
        return float(wait)
    except ValueError:
        return None
