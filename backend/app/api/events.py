"""POST /events: the one address the city calls.

It checks the key, stores the event and answers. The city waits at most five seconds and
then sends the event again, so the real work happens in `workers/inbox.py` afterwards.
If storing fails we answer 500 on purpose: the city will repeat the event, and nothing is lost.
"""

import hmac
import json
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.workers.inbox_store import CONNECTION_CHECK, InboxStore, InvalidEvent

MAX_BODY_BYTES = 1_000_000  # a rule change holds a whole document; nothing is near this size


def create_events_router(store: InboxStore, city_key: str, wake: Callable[[], None]) -> APIRouter:
    """`wake` tells the worker that there is something to do. It must return at once."""
    router = APIRouter()

    @router.post("/events", include_in_schema=False)
    @router.post("/events/", include_in_schema=False)  # an address typed with a slash at the end
    async def receive_event(request: Request) -> JSONResponse:
        """Check, store, answer. Every 200 is a promise that the event will not be lost."""
        if not _is_from_the_city(request, city_key):
            return _refuse(401, "WRONG_KEY", "This address only accepts events from the city.")
        body = await _read_body(request)
        if body is None:
            return _refuse(413, "TOO_LARGE", "An event is never this large.")
        try:
            payload: Any = json.loads(body)
        except ValueError:
            return _refuse(400, "INVALID_JSON", "The body is not valid JSON.")
        if not isinstance(payload, dict):
            return _refuse(400, "INVALID_EVENT", "An event is a JSON object.")
        if payload.get("kind") == CONNECTION_CHECK:
            return JSONResponse({})
        try:
            stored = await store.store(payload)
        except InvalidEvent as error:
            return _refuse(400, "INVALID_EVENT", str(error))
        if stored.is_new:
            wake()
        return JSONResponse({})

    return router


def _is_from_the_city(request: Request, city_key: str) -> bool:
    """Compared in constant time. Without a key of our own, nobody gets in."""
    scheme, _, sent = request.headers.get("authorization", "").partition(" ")
    same = hmac.compare_digest(sent.strip().encode(), city_key.encode())
    return bool(city_key) and scheme.lower() == "bearer" and same


async def _read_body(request: Request) -> bytes | None:
    """The body, or None when it is too large. Counted while reading, not taken on trust."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            return None
    return bytes(body)


def _refuse(status: int, code: str, message: str) -> JSONResponse:
    """An error in the same shape as everywhere else in our API."""
    return JSONResponse({"error": code, "message": message}, status_code=status)
