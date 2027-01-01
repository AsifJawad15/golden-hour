"""Asks the models in order until one gives an answer that passes our checks.

Time matters more than any single model: while judges watch, one city minute is nine real
seconds. So a busy or failing model is skipped at once and rested for a short while, and
only when every model has failed do we go round again with the time that is left.

The caller passes a `check` that turns the JSON into a value or raises `UnusableAnswer`.
A malformed or invented answer is then just one more reason to ask the next model.
When nothing works the result is None, and the caller falls back to fixed rules.
"""

import asyncio
import json
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.application.ports import CallContext
from app.config import Settings
from app.infrastructure.llm.gemini import GeminiModel
from app.infrastructure.llm.groq import GroqModel
from app.infrastructure.llm.limiter import MinuteLimiter
from app.infrastructure.llm.provider import (
    Failure,
    LanguageModel,
    ModelError,
    ModelReply,
    ModelRequest,
)
from app.infrastructure.llm.recorder import CallRecord, Recorder

log = logging.getLogger(__name__)

TOTAL_SECONDS = 30.0  # longer than a rest, so a busy model gets a second chance
SHORT_WAIT_SECONDS = 3.0  # a longer queue than this, and the next model is quicker
SHORTEST_USEFUL_CALL_SECONDS = 1.5
LONGEST_REST_SECONDS = 60.0
REST_SECONDS = {
    Failure.RATE_LIMITED: 10.0,
    Failure.SERVER_ERROR: 8.0,
    Failure.TIMEOUT: 8.0,
}


class UnusableAnswer(ValueError):
    """The answer is valid JSON but fails our checks. The message is a short code."""


@dataclass(frozen=True, slots=True)
class Answered[T]:
    """A checked answer and the name of the model that gave it."""

    value: T
    model: str


@dataclass(slots=True)
class _Lane:
    """One model with its own queue and its own rest period."""

    model: LanguageModel
    limiter: MinuteLimiter
    rests_until: float = field(default=0.0)


class ModelRouter:
    """The chain of models behind one simple question: `ask`."""

    def __init__(
        self,
        models: Sequence[LanguageModel],
        recorder: Recorder,
        *,
        requests_per_minute: int = 15,
        call_seconds: float = 12.0,
        total_seconds: float = TOTAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Each model gets a queue of its own; the clock can be replaced in tests."""
        self._lanes = [_Lane(m, MinuteLimiter(requests_per_minute, clock)) for m in models]
        self._recorder = recorder
        self._call_seconds = call_seconds
        self._total_seconds = total_seconds
        self._clock = clock

    @property
    def has_models(self) -> bool:
        """False when no key is set."""
        return bool(self._lanes)

    def resting(self) -> dict[str, float]:
        """Seconds until each model may be asked again. 0 = ready. For the health page."""
        now = self._clock()
        return {lane.model.name: round(max(0.0, lane.rests_until - now), 1) for lane in self._lanes}

    async def ask[T](
        self, request: ModelRequest, check: Callable[[dict[str, Any]], T], ctx: CallContext
    ) -> Answered[T] | None:
        """The first answer that passes `check`, or None when time or models run out."""
        deadline = self._clock() + (ctx.patience or self._total_seconds)
        able = [lane for lane in self._lanes if request.pdf is None or lane.model.reads_pdf]
        for patience in (SHORT_WAIT_SECONDS, self._total_seconds):
            for lane in tuple(able):
                time_left = deadline - self._clock() - SHORTEST_USEFUL_CALL_SECONDS
                if time_left <= 0:
                    return None
                if not await self._enter(lane, ctx.urgent, min(patience, time_left)):
                    continue
                try:
                    value = await self._call(lane, request, check, ctx, deadline)
                except ModelError as error:
                    if error.failure in (Failure.REFUSED, Failure.UNUSABLE):
                        able.remove(lane)  # the same request would fail the same way
                    continue
                return Answered(value, lane.model.name)
        return None

    async def _enter(self, lane: _Lane, urgent: bool, patience: float) -> bool:
        """Waits for the model's rest and for a place in its minute. False = too long."""
        rest = max(0.0, lane.rests_until - self._clock())
        if rest > patience:
            return False
        await asyncio.sleep(rest)
        return await lane.limiter.enter(urgent=urgent, patience=patience - rest)

    async def _call[T](
        self,
        lane: _Lane,
        request: ModelRequest,
        check: Callable[[dict[str, Any]], T],
        ctx: CallContext,
        deadline: float,
    ) -> T:
        """One attempt. It is recorded whether it worked or not, because it costs either way."""
        started = self._clock()
        timeout = min(self._call_seconds, deadline - started)
        reply = ModelReply("", 0, 0)
        try:
            async with asyncio.timeout(timeout):  # httpx limits each step, not the whole call
                reply = await lane.model.generate(request, timeout)
            value = check(_json_object(reply.text))
        except TimeoutError:
            problem = ModelError(Failure.TIMEOUT)
        except ModelError as error:
            problem = error
            reply = ModelReply("", error.input_tokens, error.output_tokens)
        except UnusableAnswer as error:
            problem = ModelError(Failure.UNUSABLE, str(error))
        except (TypeError, ValueError, KeyError, AttributeError):  # a shape no check expected
            problem = ModelError(Failure.UNUSABLE, "UNEXPECTED_SHAPE")
        else:
            self._record(lane, request, reply, started, None, ctx)
            return value
        self._record(lane, request, reply, started, problem, ctx)
        self._rest(lane, problem)
        raise problem

    def _record(
        self,
        lane: _Lane,
        request: ModelRequest,
        reply: ModelReply,
        started: float,
        problem: ModelError | None,
        ctx: CallContext,
    ) -> None:
        """Reports one attempt with its tokens and its time."""
        call = CallRecord(
            purpose=request.purpose,
            model=lane.model.name,
            prompt_version=request.prompt_version,
            latency_ms=round((self._clock() - started) * 1000),
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
            error=str(problem)[:300] if problem else None,
        )
        self._recorder.record(call, ctx)

    def _rest(self, lane: _Lane, problem: ModelError) -> None:
        """Leaves a busy or failing model alone for a while, as long as it asks for."""
        seconds = REST_SECONDS.get(problem.failure)
        if seconds is None:
            return
        seconds = min(problem.retry_after or seconds, LONGEST_REST_SECONDS)
        lane.rests_until = self._clock() + seconds
        log.info("model rests", extra={"model": lane.model.name, "why": problem.failure})


def build_router(
    settings: Settings,
    http: httpx.AsyncClient,
    recorder: Recorder,
    *,
    total_seconds: float = TOTAL_SECONDS,
) -> ModelRouter:
    """Gemini models in the order of the settings, then Groq. No keys = no models, no error.

    Scripts that prepare things in advance can afford a longer `total_seconds`.
    """
    models: list[LanguageModel] = []
    if settings.gemini_api_key:
        models += [
            GeminiModel(http, settings.gemini_api_key, name) for name in settings.gemini_model_chain
        ]
    if settings.groq_api_key:
        models.append(GroqModel(http, settings.groq_api_key))
    if not models:
        log.warning("no language model key is set; messages are read by fixed rules only")
    return ModelRouter(
        models,
        recorder,
        requests_per_minute=settings.llm_requests_per_minute,
        call_seconds=settings.llm_timeout_seconds,
        total_seconds=total_seconds,
    )


def _json_object(text: str) -> dict[str, Any]:
    """The answer as a JSON object, or `UnusableAnswer`."""
    try:
        value = json.loads(text)
    except ValueError as error:
        raise UnusableAnswer("MALFORMED_JSON") from error
    if not isinstance(value, dict):
        raise UnusableAnswer("NOT_AN_OBJECT")
    return value
