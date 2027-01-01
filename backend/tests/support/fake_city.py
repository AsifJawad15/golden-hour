"""A small Byte City in memory, for tests of everything that talks to the real one.

It follows captures/openapi.json for the parts we use. Tests can make a bank fail on the
next action: refuse it (503), lose it (504, nothing happened) or do it and not say so
(504, but it worked). `knows_keys=False` plays a bank that ignores Idempotency-Key.
"""

import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.infrastructure.city.mapping import CITY_TIMEZONE

KEY = "test-key"
STARTS_AT = datetime(2027, 1, 1, 22, 50, tzinfo=CITY_TIMEZONE)
ENDS_AT = datetime(2027, 1, 1, 23, 55, tzinfo=CITY_TIMEZONE)

DOWN = "503"
LOST = "504, it did not work"
SILENT = "504, but it worked"


@dataclass
class FakeRun:
    """One run as the city keeps it."""

    run_id: str
    banks: tuple[str, ...]
    seconds_per_minute: int = 1
    status: str = "JOINING"
    started: datetime | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    tokens: dict[str, str] = field(default_factory=dict)
    connected: list[str] = field(default_factory=list)
    cases: dict[str, dict[str, Any]] = field(default_factory=dict)
    actions: dict[str, dict[str, Any]] = field(default_factory=dict)
    keys: dict[str, str] = field(default_factory=dict)  # Idempotency-Key -> action id
    freezes: dict[str, dict[str, Any]] = field(default_factory=dict)
    requests: list[dict[str, Any]] = field(default_factory=list)  # what LIST_REQUESTS shows

    def now(self) -> datetime:
        """City time. It stands at the start until every bank is connected."""
        if self.started is None:
            return STARTS_AT
        minutes = (datetime.now(UTC) - self.started).total_seconds() / self.seconds_per_minute
        return STARTS_AT + timedelta(minutes=minutes)


class CityProblem(Exception):
    """An error answer in the city's own shape."""

    def __init__(self, status: int, code: str, **more: Any) -> None:
        """`more` holds extra fields, such as the case that already has a message."""
        self.status = status
        self.body = {"error": code, "message": code, **more}


class FakeCity:
    """The city's records and its API. Tests change its public fields to set the scene."""

    def __init__(self) -> None:
        """A city where everything works."""
        self.runs: dict[str, FakeRun] = {}
        self.faults: deque[str] = deque()  # one is used up by each action sent
        self.knows_keys = True
        self.shows_silent_actions = True  # does the case file list what a silent bank did?
        self.minutes = {"REQUEST_FREEZE": 0.3, "LIST_REQUESTS": 0.05}  # others: 0.1
        self.accounts: dict[str, dict[str, Any]] = {}
        self.transfers: dict[str, list[dict[str, Any]]] = {}  # account id -> newest first
        self.documents: list[dict[str, Any]] = []
        self.calls: list[str] = []  # "METHOD /path" of every request
        self.failing_lookups: deque[int] = deque()  # status codes for the next GETs
        self.app = self._build_app()

    # --- What tests do ------------------------------------------------------------------

    def start_run(self, run_id: str = "R-1", banks: tuple[str, ...] = ("BCB", "NEON")) -> FakeRun:
        """A new night. Reusing a name replaces the old run, as a restarted city does."""
        run = self.runs[run_id] = FakeRun(run_id, banks)
        for bank in banks:
            run.tokens[bank] = uuid.uuid4().hex
            self.emit(run, "BANK_JOINED", bank=bank, name=bank.title(), token=run.tokens[bank])
        return run

    def emit(self, run: FakeRun, kind: str, **content: Any) -> dict[str, Any]:
        """Something happened: writes the next event of a run and returns it."""
        event = {
            "run_id": run.run_id,
            "n": len(run.events) + 1,
            "kind": kind,
            "at": run.now().isoformat(),
            **content,
        }
        run.events.append(event)
        return event

    def message(self, run: FakeRun, message_id: str, text: str = "help") -> dict[str, Any]:
        """A customer writes."""
        customer = {"id": "C-1", "name": "Test Caller", "accounts": ["BC-1"]}
        return self.emit(
            run,
            "MESSAGE",
            id=message_id,
            bank="BCB",
            customer=customer,
            text=text,
            transfer_ref=None,
            attachments=[],
        )

    def finish_actions(self, run: FakeRun) -> list[dict[str, Any]]:
        """ACTION_RESULT events of every action that is ready and has not been reported."""
        ready = [a for a in run.actions.values() if self._is_ready(run, a) and not a["reported"]]
        for action in ready:
            action["reported"] = True
        return [
            self.emit(run, "ACTION_RESULT", action_id=a["action_id"], result=self._result(run, a))
            for a in ready
        ]

    def end_run(self, run: FakeRun) -> dict[str, Any]:
        """The night is over."""
        run.status = "ENDED"
        return self.emit(run, "RUN_ENDED")

    def freeze_requests(self, run: FakeRun) -> int:
        """How many freezes the banks really received. The number that must never be 2."""
        return len(run.requests)

    # --- How the city behaves --------------------------------------------------------------

    def _is_ready(self, run: FakeRun, action: dict[str, Any]) -> bool:
        """Has the action's city time passed?"""
        return run.now() >= datetime.fromisoformat(action["ready_at"])

    def _result(self, run: FakeRun, action: dict[str, Any]) -> dict[str, Any] | None:
        """What came out of an action, or None while it is not ready. Banks accept everything."""
        if not self._is_ready(run, action):
            return None
        kind, asked = action["type"], action["asked"]
        if kind == "REQUEST_FREEZE":
            if "freeze_id" not in action:
                action["freeze_id"] = f"FZ-{len(run.freezes) + 1}"
                run.freezes[action["freeze_id"]] = {
                    "freeze_id": action["freeze_id"],
                    "account_id": asked["account_id"],
                    "amount": asked["amount"],
                    "basis": asked["basis"],
                    "kind": "TEMPORARY",
                    "status": "ACTIVE",
                }
            return {"status": "ACCEPTED", "freeze_id": action["freeze_id"], "kind": "TEMPORARY"}
        if kind == "LIST_REQUESTS":
            return {"requests": [self._listed(run, r) for r in run.requests]}
        if kind == "SEND_CODE":
            return {"phone": "01XXX-110234", "code": "569847"}
        return {"status": "AVAILABLE", "evidence_id": "ST-1", "text": "...", "attachments": []}

    def _listed(self, run: FakeRun, request: dict[str, Any]) -> dict[str, Any]:
        """One line of LIST_REQUESTS. Like the real one, it names no action id."""
        result = self._result(run, run.actions[request["action_id"]])
        shown = {k: v for k, v in request.items() if k != "action_id"}
        return shown | (result or {"status": "PENDING"})

    def _start_action(
        self, run: FakeRun, case: dict[str, Any], asked: dict[str, Any], key: str | None
    ) -> dict[str, Any]:
        """Starts an action, or returns the first one when the bank knows the key."""
        known = run.keys.get(key or "") if self.knows_keys else None
        if known:
            return run.actions[known]
        now = run.now()
        action = {
            "action_id": f"A-{len(run.actions) + 1}",
            "case_id": case["case_id"],
            "type": asked["type"],
            "started_at": now.isoformat(),
            "ready_at": (now + timedelta(minutes=self.minutes.get(asked["type"], 0.1))).isoformat(),
            "asked": asked,
            "reported": False,
        }
        run.actions[action["action_id"]] = action
        case["action_ids"].append(action["action_id"])
        if key:
            run.keys[key] = action["action_id"]
        if asked["type"] == "REQUEST_FREEZE":
            run.requests.append(
                {
                    "sent_at": now.isoformat(),
                    "account_id": asked["account_id"],
                    "amount": asked["amount"],
                    "basis": asked["basis"],
                    "action_id": action["action_id"],
                }
            )
        return action

    # --- HTTP ---------------------------------------------------------------------------------

    def _run(self, run_id: str) -> FakeRun:
        """The run with this name, or the city's 404."""
        if run_id not in self.runs:
            raise CityProblem(404, "RUN_NOT_FOUND")
        return self.runs[run_id]

    def _build_app(self) -> FastAPI:
        """The routes. Each does what the city's API description says, and nothing more."""
        app = FastAPI()

        @app.middleware("http")
        async def check(request: Request, call_next: Any) -> Response:
            """Records the call, checks the key, and fails look-ups on request."""
            self.calls.append(f"{request.method} {request.url.path}")
            if request.headers.get("authorization") != f"Bearer {KEY}":
                return JSONResponse({"error": "WRONG_KEY", "message": ""}, 401)
            if request.method == "GET" and self.failing_lookups:
                status = self.failing_lookups.popleft()
                code = {429: "SLOW_DOWN", 503: "BANK_UNAVAILABLE"}.get(status, "BROKEN")
                return JSONResponse({"error": code, "message": ""}, status)
            return await call_next(request)

        @app.exception_handler(CityProblem)
        async def problem(_: Request, error: CityProblem) -> JSONResponse:
            """Turns a CityProblem into an answer."""
            return JSONResponse(error.body, error.status)

        @app.get("/v1/runs/{run_id}")
        async def state(run_id: str) -> dict[str, Any]:
            """Where a run is, with the case files."""
            run = self._run(run_id)
            hidden = {a["action_id"] for a in run.actions.values() if a.get("silent")}
            if self.shows_silent_actions:
                hidden = set()
            return {
                "run_id": run_id,
                "status": run.status,
                "at": run.now().isoformat(),
                "ends_at": ENDS_AT.isoformat(),
                "messages": [e["id"] for e in run.events if e["kind"] == "MESSAGE"],
                "cases": [
                    c | {"action_ids": [a for a in c["action_ids"] if a not in hidden]}
                    for c in run.cases.values()
                ],
            }

        @app.get("/v1/runs/{run_id}/inbox")
        async def inbox(run_id: str, after: int = 0) -> dict[str, Any]:
            """Every event after a number."""
            return {"events": [e for e in self._run(run_id).events if e["n"] > after]}

        @app.post("/v1/runs/{run_id}/banks/{bank}/connect")
        async def connect(run_id: str, bank: str, body: dict[str, str]) -> dict[str, Any]:
            """Checks a token. The last bank to connect starts the clock."""
            run = self._run(run_id)
            if body["token"] != run.tokens.get(bank):
                raise CityProblem(403, "TOKEN_INVALID")
            if bank not in run.connected:
                run.connected.append(bank)
            if set(run.connected) == set(run.banks) and run.status == "JOINING":
                run.status, run.started = "RUNNING", datetime.now(UTC)
                self.emit(
                    run,
                    "RUN_STARTED",
                    starts_at=STARTS_AT.isoformat(),
                    ends_at=ENDS_AT.isoformat(),
                    seconds_per_minute=float(run.seconds_per_minute),
                )
            return {"bank": bank, "connected": True}

        @app.get("/v1/runs/{run_id}/accounts/{account_id}")
        async def account(run_id: str, account_id: str) -> dict[str, Any]:
            """An account that the test put there."""
            self._run(run_id)
            if account_id not in self.accounts:
                raise CityProblem(404, "ACCOUNT_NOT_FOUND")
            return self.accounts[account_id]

        @app.get("/v1/runs/{run_id}/accounts/{account_id}/transfers")
        async def transfers(run_id: str, account_id: str, request: Request) -> dict[str, Any]:
            """At most 200 transfers between `from` and `to`, newest first."""
            self._run(run_id)
            if account_id not in self.transfers:
                raise CityProblem(404, "ACCOUNT_NOT_FOUND")
            first = request.query_params.get("from", "")
            last = request.query_params.get("to", "9999")
            shown = [t for t in self.transfers[account_id] if first <= t["at"] <= last]
            return {"account_id": account_id, "transfers": shown[:200]}

        @app.get("/v1/runs/{run_id}/transfers/{ref}")
        async def transfer(run_id: str, ref: str) -> dict[str, Any]:
            """No test needs a single transfer that exists."""
            self._run(run_id)
            raise CityProblem(404, "TRANSFER_NOT_FOUND")

        @app.get("/v1/runs/{run_id}/freezes/{freeze_id}")
        async def freeze(run_id: str, freeze_id: str) -> dict[str, Any]:
            """A freeze that an action made."""
            freezes = self._run(run_id).freezes
            if freeze_id not in freezes:
                raise CityProblem(404, "FREEZE_NOT_FOUND")
            return freezes[freeze_id]

        @app.get("/v1/runs/{run_id}/actions/{action_id}")
        async def action(run_id: str, action_id: str) -> dict[str, Any]:
            """An action, with its result once it is ready."""
            run = self._run(run_id)
            if action_id not in run.actions:
                raise CityProblem(404, "ACTION_NOT_FOUND")
            found = run.actions[action_id]
            fields = ("action_id", "case_id", "type", "started_at", "ready_at")
            return {f: found[f] for f in fields} | {"result": self._result(run, found)}

        @app.post("/v1/runs/{run_id}/cases", status_code=201)
        async def open_case(run_id: str, body: dict[str, list[str]]) -> dict[str, str]:
            """A new case. A message can be in one case only."""
            run = self._run(run_id)
            for case in run.cases.values():
                if set(body["message_ids"]) & set(case["message_ids"]):
                    raise CityProblem(409, "MESSAGE_IN_CASE", case_id=case["case_id"])
            case_id = f"K-{len(run.cases) + 1}"
            run.cases[case_id] = {
                "case_id": case_id,
                "message_ids": body["message_ids"],
                "action_ids": [],
                "closed": False,
            }
            return {"case_id": case_id}

        @app.post("/v1/runs/{run_id}/cases/{case_id}/messages")
        async def add_message(run_id: str, case_id: str, body: dict[str, str]) -> dict[str, str]:
            """One more message for a case."""
            cases = self._run(run_id).cases
            for case in cases.values():
                if body["message_id"] in case["message_ids"]:
                    raise CityProblem(409, "MESSAGE_IN_CASE", case_id=case["case_id"])
            cases[case_id]["message_ids"].append(body["message_id"])
            return {"case_id": case_id}

        @app.post("/v1/runs/{run_id}/cases/{case_id}/close")
        async def close(run_id: str, case_id: str, body: dict[str, Any]) -> dict[str, str]:
            """Closes a case, once."""
            case = self._run(run_id).cases[case_id]
            if case["closed"]:
                raise CityProblem(409, "CASE_CLOSED")
            case["closed"] = True
            return {"case_id": case_id, "outcome": body["outcome"]}

        @app.post("/v1/runs/{run_id}/cases/{case_id}/actions", status_code=202)
        async def start_action(run_id: str, case_id: str, request: Request) -> dict[str, str]:
            """Starts an action, unless the test planned a failure for this one."""
            run = self._run(run_id)
            case = run.cases.get(case_id)
            if case is None:
                raise CityProblem(404, "CASE_NOT_FOUND")
            if case["closed"]:
                raise CityProblem(409, "CASE_CLOSED")
            fault = self.faults.popleft() if self.faults else ""
            if fault == DOWN:
                raise CityProblem(503, "BANK_UNAVAILABLE")
            if fault == LOST:
                raise CityProblem(504, "BANK_TIMEOUT")
            key = request.headers.get("idempotency-key")
            started = self._start_action(run, case, await request.json(), key)
            if fault == SILENT:
                started["silent"] = True
                raise CityProblem(504, "BANK_TIMEOUT")
            return {"action_id": started["action_id"], "ready_at": started["ready_at"]}

        @app.get("/v1/documents")
        async def documents(limit: int = 20, offset: int = 0) -> dict[str, Any]:
            """One page of the library."""
            page = self.documents[offset : offset + limit]
            more = offset + limit < len(self.documents)
            path = f"/v1/documents?limit={limit}&offset={offset + limit}" if more else None
            return {"total": len(self.documents), "next": path, "documents": page}

        return app
