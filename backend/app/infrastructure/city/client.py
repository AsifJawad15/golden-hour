"""Byte City over HTTP: implements `application.ports.City`.

Three kinds of request, three ways to fail:

- Look-ups change nothing. They get a short timeout and a few retries.
- Small writes (connect, open case, add message, reply, close) are retried too. When an
  earlier try got no answer and the city then says "already done", that is success.
- Actions are sent exactly once per call, because a second freeze is worse than a late one.
  The outbox worker decides what to do when there was no clear answer.

The exception tells the caller what is known: `BankUnavailable` = it did not happen,
`BankTimeout` = it may have happened, `CityError` = the city refused, with its code.
"""

import asyncio
import random
from collections import defaultdict
from datetime import datetime
from http import HTTPStatus
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.application.ports import BankTimeout, BankUnavailable, CityError, StartedAction
from app.domain.models import Account, AccountTransfer, Freeze, Transfer
from app.infrastructure.city.limiter import RateLimiter
from app.infrastructure.city.mapping import (
    to_account,
    to_account_transfer,
    to_freeze,
    to_time,
    to_transfer,
)

LOOKUP_TIMEOUT = httpx.Timeout(4.0, connect=2.0)
ACTION_TIMEOUT = httpx.Timeout(10.0, connect=2.0)
TRIES = 4
TRANSFERS_PER_PAGE = 200
DOCUMENTS_PER_PAGE = 50
OUTSIDE_A_RUN = ""

# The request never left our side, so it certainly did not happen.
NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class CityClient:
    """All requests to the city, with its speed limit and its errors already dealt with."""

    def __init__(
        self,
        url: str,
        key: str,
        fingerprint_salt: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """`transport` is for tests, which answer the requests themselves."""
        self._salt = fingerprint_salt
        self._limiters: defaultdict[str, RateLimiter] = defaultdict(RateLimiter)
        self._http = httpx.AsyncClient(
            base_url=url,
            headers={"Authorization": f"Bearer {key}"},
            timeout=LOOKUP_TIMEOUT,
            limits=httpx.Limits(max_connections=40, max_keepalive_connections=20),
            transport=transport,
        )

    async def close(self) -> None:
        """Closes the connections when the service stops."""
        await self._http.aclose()

    # --- The run ----------------------------------------------------------------------

    async def connect_bank(self, run: str, bank: str, token: str) -> None:
        """Safe to repeat: the city accepts the same token again."""
        await self._write(run, _path("runs", run, "banks", bank, "connect"), {"token": token})

    async def run_state(self, run: str) -> dict[str, Any]:
        """City time, status, and the city's own file of each of our cases."""
        return (await self._get(run, _path("runs", run))).json()

    async def events_after(self, run: str, n: int) -> list[dict[str, Any]]:
        """Every event after number `n`, in order, to catch up with what we missed."""
        answer = await self._get(run, _path("runs", run, "inbox"), {"after": n})
        return answer.json()["events"]

    # --- Look-ups ---------------------------------------------------------------------

    async def transfer(self, run: str, ref: str) -> Transfer | None:
        """One transfer by its id, or None when the city has no such transfer."""
        data = await self._find(run, _path("runs", run, "transfers", ref))
        return to_transfer(data) if data else None

    async def account(self, run: str, account_id: str) -> Account | None:
        """One account, or None. Its phone number is already replaced by a fingerprint."""
        data = await self._find(run, _path("runs", run, "accounts", account_id))
        return to_account(data, self._salt) if data else None

    async def account_transfers(
        self, run: str, account_id: str, since: datetime | None = None
    ) -> list[AccountTransfer]:
        """Newest first. Without `since`, the newest 200; with it, every one since then.

        Raises ACCOUNT_NOT_FOUND for an unknown account: an empty list would look like
        an account that never moved any money.
        """
        path = _path("runs", run, "accounts", account_id, "transfers")
        found: dict[str, AccountTransfer] = {}
        window = {"from": since.isoformat()} if since else {}
        while True:
            page = (await self._get(run, path, window)).json()["transfers"]
            new = [to_account_transfer(t) for t in page if t["ref"] not in found]
            found |= {t.ref: t for t in new}
            if since is None or len(page) < TRANSFERS_PER_PAGE or not new:
                return list(found.values())
            # `to` includes its own minute, so pages overlap; `found` removes the repeats.
            window["to"] = page[-1]["at"]

    async def freeze(self, run: str, freeze_id: str) -> Freeze | None:
        """A freeze as it is now, or None."""
        data = await self._find(run, _path("runs", run, "freezes", freeze_id))
        return to_freeze(data) if data else None

    async def action(self, run: str, action_id: str) -> dict[str, Any] | None:
        """An action; its `result` is None until it has finished."""
        return await self._find(run, _path("runs", run, "actions", action_id))

    async def file(self, run: str, file_id: str) -> bytes:
        """The bytes of a PDF that a caller sent."""
        return (await self._get(run, _path("runs", run, "files", file_id))).content

    async def download(self, run: str, url: str) -> bytes:
        """The bytes behind an attachment's own address.

        A bank's new document and a caller's file live at different addresses, so we follow
        the one we were given, but only inside the city's API: our key goes with the request.
        """
        path = urlsplit(url).path
        if not path.startswith("/v1/"):
            raise CityError("BAD_ATTACHMENT", "The attachment is not inside the city's API.")
        return (await self._get(run, path)).content

    # --- Writes -----------------------------------------------------------------------

    async def reply(self, run: str, message_id: str, text: str) -> None:
        """Answers a customer without opening a case."""
        await self._write(
            run, _path("runs", run, "messages", message_id, "reply"), {"message": text}
        )

    async def open_case(self, run: str, message_ids: list[str]) -> str:
        """Returns the existing case when a message already has one, so a restart is harmless."""
        try:
            opened = await self._write(
                run, _path("runs", run, "cases"), {"message_ids": message_ids}
            )
            return opened["case_id"]
        except CityError as error:
            if error.code != "MESSAGE_IN_CASE":
                raise
            case_id: str = error.details["case_id"]
        for message_id in message_ids:
            await self.add_message(run, case_id, message_id)
        return case_id

    async def add_message(self, run: str, case_id: str, message_id: str) -> None:
        """Adds a message to a case. Fine when it is already in that same case."""
        try:
            await self._write(
                run, _path("runs", run, "cases", case_id, "messages"), {"message_id": message_id}
            )
        except CityError as error:
            already_there = error.details.get("case_id") == case_id
            if error.code != "MESSAGE_IN_CASE" or not already_there:
                raise

    async def start_action(
        self, run: str, case_id: str, action: dict[str, Any], idempotency_key: str
    ) -> StartedAction:
        """Sent once. Only SLOW_DOWN is retried here, because then nothing was started."""
        path = _path("runs", run, "cases", case_id, "actions")
        headers = {"Idempotency-Key": idempotency_key}
        for attempt in range(TRIES):
            await self._limiters[run].wait(urgent=True)
            try:
                response = await self._http.post(
                    path, json=action, headers=headers, timeout=ACTION_TIMEOUT
                )
            except NEVER_SENT as error:
                raise BankUnavailable("NOT_SENT", type(error).__name__) from error
            except httpx.TransportError as error:
                raise BankTimeout("NO_ANSWER", type(error).__name__) from error
            problem = _problem(response)
            if problem is None:
                started = response.json()
                return StartedAction(started["action_id"], to_time(started["ready_at"]))
            if problem.code != "SLOW_DOWN":
                raise problem
            await _back_off(attempt)
        raise BankUnavailable("SLOW_DOWN", "the city kept asking us to slow down")

    async def close_case(
        self,
        run: str,
        case_id: str,
        outcome: str,
        message_to_caller: str,
        report_to_bank: str,
        evidence: list[str],
    ) -> None:
        """Closes a case for good. CASE_CLOSED after an unanswered try means that it worked."""
        await self._write(
            run,
            _path("runs", run, "cases", case_id, "close"),
            {
                "outcome": outcome,
                "message_to_caller": message_to_caller,
                "report_to_bank": report_to_bank,
                "evidence": evidence,
            },
            done_when="CASE_CLOSED",
        )

    # --- Bank documents, outside any run --------------------------------------------------

    async def documents(self) -> list[dict[str, Any]]:
        """Every bank document in the library, from all pages."""
        documents: list[dict[str, Any]] = []
        while True:
            window = {"limit": DOCUMENTS_PER_PAGE, "offset": len(documents)}
            page = (await self._get(OUTSIDE_A_RUN, "/v1/documents", window)).json()
            documents += page["documents"]
            if not page["next"] or not page["documents"]:
                return documents

    async def document_file(self, document_id: str) -> bytes:
        """The PDF of a bank document that has no text."""
        path = _path("documents", document_id, "file")
        return (await self._get(OUTSIDE_A_RUN, path)).content

    # --- How requests are sent --------------------------------------------------------------

    async def _find(self, run: str, path: str) -> dict[str, Any] | None:
        """A look-up that may find nothing. A missing *run* is an error, not an empty answer."""
        try:
            return (await self._get(run, path)).json()
        except CityError as error:
            if error.code.endswith("_NOT_FOUND") and error.code != "RUN_NOT_FOUND":
                return None
            raise

    async def _get(
        self, run: str, path: str, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        """A look-up that must find something."""
        return await self._with_retries(run, "GET", path, params=params)

    async def _write(
        self, run: str, path: str, body: dict[str, Any], *, done_when: str | None = None
    ) -> dict[str, Any]:
        """A small change that is safe to send twice."""
        response = await self._with_retries(run, "POST", path, json=body, done_when=done_when)
        return response.json()

    async def _with_retries(
        self, run: str, method: str, path: str, *, done_when: str | None = None, **request: Any
    ) -> httpx.Response:
        """`done_when` is the error that means "an earlier try of ours already worked"."""
        unanswered = False
        for attempt in range(TRIES):
            await self._limiters[run].wait()
            try:
                response = await self._http.request(method, path, **request)
            except httpx.TransportError as error:
                unanswered = unanswered or not isinstance(error, NEVER_SENT)
                problem: CityError = BankTimeout("NO_ANSWER", type(error).__name__)
            else:
                answer = _problem(response)
                if answer is None or (unanswered and answer.code == done_when):
                    return response
                if not _worth_repeating(answer):
                    raise answer
                unanswered = unanswered or isinstance(answer, BankTimeout)
                problem = answer
            if attempt < TRIES - 1:
                await _back_off(attempt)
        raise problem


def _path(*parts: str) -> str:
    """Ids come from customers' messages too, so they are escaped and can't change the path."""
    return "/v1/" + "/".join(quote(part, safe="") for part in parts)


def _problem(response: httpx.Response) -> CityError | None:
    """The city's error as an exception, or None when the answer is good."""
    if response.is_success:
        return None
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    code = str(body.get("error") or f"HTTP_{response.status_code}")
    message = str(body.get("message", ""))
    if response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
        code = "SLOW_DOWN"
    if code == "SLOW_DOWN":
        return CityError(code, message, body)
    if response.status_code == HTTPStatus.SERVICE_UNAVAILABLE:
        return BankUnavailable(code, message, body)
    if response.status_code >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return BankTimeout(code, message, body)
    return CityError(code, message, body)


def _worth_repeating(error: CityError) -> bool:
    """Trouble that passes, unlike a refusal, which would only be repeated."""
    return error.code == "SLOW_DOWN" or isinstance(error, BankUnavailable | BankTimeout)


async def _back_off(attempt: int) -> None:
    """0.15 s, 0.3 s, 0.6 s, ... with jitter, so parallel look-ups do not return together."""
    await asyncio.sleep(0.15 * 2**attempt * random.uniform(0.7, 1.3))
