"""Sends our actions to the city: none lost, and no freeze ever asked for twice.

An `OutboxAction` is stored before it is sent, so its row always says what we know:

    QUEUED    we decided on it. It has not happened, or it is being sent at this moment
    UNKNOWN   it was sent and there was no clear answer: it may have happened
    STARTED   the city accepted it and will have the result at `ready_at`
    DONE      we have the result
    FAILED    the city refused it; `error` holds the code

What moves a row from one state to the next:

    QUEUED  -> STARTED   the city accepted it
    QUEUED  -> QUEUED    503, or the request never left: wait half to two city minutes
    QUEUED  -> UNKNOWN   504, no answer, or we crashed while sending
    QUEUED  -> FAILED    refused for good, such as CASE_CLOSED
    UNKNOWN -> STARTED   it did happen, or a repeat with the same key was accepted
    UNKNOWN -> DONE      a freeze whose answer we read from the bank's own list
    UNKNOWN -> QUEUED    a freeze that certainly did not happen
    STARTED -> DONE      its result arrived, or we fetched it

Before a request leaves, its QUEUED row is marked SENDING (in `error`) and saved. If we crash
in the middle, the next process finds that mark and treats the row like a bank that did not
answer. Without it, the row would look as if it had never been sent, and we would send twice.
The status itself stays QUEUED meanwhile, because the workflow writes "the bank did not answer"
into the case when it sees UNKNOWN, and that must only be there when it is true.

Settling an UNKNOWN action goes from cheap and certain to slow:

 1. The city's own file of the case lists the actions it started. Exactly one action there
    that we don't know, of this type and not older than this row, and no other row it could
    belong to: that is ours. It becomes STARTED. This costs no city time.
 2. Anything but a freeze is sent again with the same Idempotency-Key. Banks that know the
    key return the first action. At the others a repeat does no harm: asking, confirming,
    releasing or approving twice leaves the same situation as once.
 3. A freeze is never sent again on a guess, because not every bank knows keys and a second
    freeze would take honest money. We ask for LIST_REQUESTS in the same case and look for
    our account, amount and basis:
        found, answered   the bank's answer becomes our result: DONE
        found, PENDING    it did happen; look again when the bank should be ready
        not found         it did not happen: QUEUED, and only now may it be sent again
    Each list belongs to one attempt (its key holds the attempt number), so an old list can
    never vouch for a newer request.

Results normally arrive as ACTION_RESULT events (see `inbox.py`, which calls
`record_result`). As a safety net we ask for a result that is a city minute late.
"""

import asyncio
import logging
import random
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ports import BankTimeout, BankUnavailable, City, CityError, StartedAction
from app.infrastructure.city.mapping import to_time
from app.infrastructure.db.session import Database
from app.infrastructure.db.tables import Case, OutboxAction, Run
from app.observability.redaction import mask_json, safe_error
from app.workers.clock import CityClock
from app.workers.handler_port import ActionChanged
from app.workers.loops import Signal, TaskPool

log = logging.getLogger(__name__)

OPEN = ("QUEUED", "UNKNOWN", "STARTED")
FREEZE = "REQUEST_FREEZE"
LIST = "LIST_REQUESTS"
SENDING = "SENDING"  # in `error` of a QUEUED row: the request may have left already
RECHECK = "recheck:"  # keys of the lists we ask for ourselves: recheck:<row>:<attempt>:<round>
NOT_YET = frozenset({"RUN_NOT_STARTED", "SLOW_DOWN"})  # refused now, fine in a moment
SAME_REQUEST = ("account_id", "amount", "basis")
ANSWER_FIELDS = ("status", "freeze_id", "kind", "renewed", "reason")

LEASE = timedelta(seconds=30)  # longer than any request; then somebody else may take the row
USUAL_FREEZE_MINUTES = 5  # a freeze takes about 6, and a list 1
CLOCK_TOLERANCE = timedelta(minutes=1)  # between our idea of city time and the city's
ANNOUNCE_TRIES = 3


@dataclass(frozen=True, slots=True)
class Job:
    """One claimed row: everything needed to work on it outside a transaction."""

    id: uuid.UUID
    run: Run
    case_id: uuid.UUID
    city_case_id: str
    type: str
    params: dict[str, Any]
    key: str
    status: str  # what we knew when we claimed it
    city_action_id: str | None
    attempts: int
    created_at: datetime

    @property
    def clock(self) -> CityClock:
        """City time in this action's run."""
        return CityClock.of(self.run)

    @property
    def log_fields(self) -> dict[str, Any]:
        """The ids that let somebody follow this action through the logs."""
        return {
            "run": str(self.run.id),
            "case": str(self.case_id),
            "action": str(self.id),
            "kind": self.type,
            "attempt": self.attempts,
        }


class Outbox:
    """Takes due rows from the table, sends them, and settles the ones without an answer."""

    def __init__(
        self,
        database: Database,
        city: City,
        on_action_changed: ActionChanged,
        *,
        signal: Signal | None = None,
        inbox_signal: Signal | None = None,
        concurrency: int = 8,
    ) -> None:
        """`signal` wakes this loop; `inbox_signal` wakes the one that waits for our results."""
        self._database = database
        self._city = city
        self._on_action_changed = on_action_changed
        self._signal = signal or Signal()
        self._inbox_signal = inbox_signal or Signal()
        self._concurrency = concurrency
        self._jobs = TaskPool()
        self._announcements = TaskPool()

    # --- The loop -----------------------------------------------------------------------

    def wake(self) -> None:
        """There is a new action: don't wait for the next pass."""
        self._signal.set()

    async def run(self) -> None:
        """Works until it is cancelled. Looks twice a second even when nobody wakes it."""
        while True:
            await self.step()
            await self._signal.wait(0.5)

    async def step(self) -> None:
        """Starts work on every row that is due. Does not wait for the work to finish."""
        for job in await self._claim(self._concurrency - len(self._jobs)):
            self._jobs.start(job.id, self._work(job))

    async def drain(self, seconds: float) -> None:
        """Before shutdown: lets running requests and announcements finish."""
        await self._jobs.drain(seconds)
        await self._announcements.drain(seconds)

    async def recover(self) -> None:
        """After a restart: settle what was being sent, and announce again what had changed.

        We can't know whether the last announcements reached the workflow before the crash,
        so it hears them again. It must be able to take the same one twice.
        """
        async with self._database.transaction() as session:
            await session.execute(
                update(OutboxAction)
                .where(or_(OutboxAction.status == "UNKNOWN", OutboxAction.error == SENDING))
                .values(next_attempt_at=func.now())
            )
            changed = await session.scalars(
                select(OutboxAction.id)
                .join(Run)
                .where(
                    Run.status == "RUNNING",
                    OutboxAction.status.in_(("UNKNOWN", "DONE", "FAILED")),
                    OutboxAction.idempotency_key.not_like(f"{RECHECK}%"),
                )
                .order_by(OutboxAction.created_at)
            )
            for action_id in changed.all():
                self._announce(action_id)

    # --- Choosing what to do ------------------------------------------------------------

    async def _claim(self, limit: int) -> list[Job]:
        """Takes due rows and moves their next turn into the future, so each has one worker.

        An action waits while its case has no city id yet. While a run is joining or over,
        nothing can be sent.
        """
        async with self._database.transaction() as session:
            await _give_up_in_ended_runs(session)
            if limit <= 0:
                return []
            due = await session.execute(
                select(OutboxAction, Run, Case.city_case_id)
                .join(Run, OutboxAction.run_id == Run.id)
                .join(Case, OutboxAction.case_id == Case.id)
                .where(
                    OutboxAction.status.in_(OPEN),
                    OutboxAction.next_attempt_at <= func.now(),
                    OutboxAction.id.not_in(self._jobs.keys()),
                    Run.status == "RUNNING",
                    Case.city_case_id.is_not(None),
                )
                .order_by(OutboxAction.next_attempt_at)
                .limit(limit)
                .with_for_update(of=OutboxAction, skip_locked=True)
            )
            jobs: list[Job] = []
            cut_off: list[Job] = []
            for row, run, city_case_id in due.all():
                interrupted = row.status == "QUEUED" and row.error == SENDING
                sending = row.status == "QUEUED" and not interrupted
                jobs.append(
                    Job(
                        id=row.id,
                        run=run,
                        case_id=row.case_id,
                        city_case_id=city_case_id,
                        type=row.type,
                        params=row.params,
                        key=row.idempotency_key,
                        status="UNKNOWN" if interrupted else row.status,
                        city_action_id=row.city_action_id,
                        attempts=row.attempts + sending,
                        created_at=row.created_at,
                    )
                )
                if interrupted:
                    row.status, row.error = "UNKNOWN", "INTERRUPTED"
                    cut_off.append(jobs[-1])
                if sending:
                    row.error = SENDING
                    row.attempts += 1
                row.next_attempt_at = func.now() + LEASE
        for job in cut_off:
            self._announce(job.id, job.key)
        return jobs

    async def _work(self, job: Job) -> None:
        """Does the one thing this row needs next: send, settle, or fetch a late result."""
        try:
            if job.status == "QUEUED":
                await self._send(job)
            elif job.status == "UNKNOWN":
                await self._settle(job)
            else:
                await self._collect(job)
        except Exception as error:
            log.exception("action not handled", extra=job.log_fields)
            # While sending, anything may have happened. Otherwise we know what we knew before.
            status = "UNKNOWN" if job.status == "QUEUED" else None
            await self._save(job, status=status, error=safe_error(error), wait_minutes=0.5)
        finally:
            self._signal.set()

    # --- Sending ------------------------------------------------------------------------

    async def _send(self, job: Job) -> None:
        """One request to the city, and the exact meaning of its answer written down."""
        # Our run id makes the key unique: the city's names repeat, and so can the workflow's keys.
        key = f"{job.run.id.hex[:12]}:{job.key}"
        action = {"type": job.type, **job.params}
        try:
            started = await self._city.start_action(
                job.run.city_run_id, job.city_case_id, action, key
            )
        except BankUnavailable as error:
            # This try did not happen. An earlier one still may have, so UNKNOWN stays UNKNOWN.
            log.warning("bank unavailable", extra=job.log_fields | {"code": error.code})
            await self._save(
                job,
                status=job.status,
                error=error.code,
                wait_minutes=min(2.0, 0.5 * 2 ** (job.attempts - 1)) * random.uniform(0.8, 1.2),
            )
        except BankTimeout as error:
            log.warning("no clear answer", extra=job.log_fields | {"code": error.code})
            wait = 0.0 if job.attempts == 1 else min(2.0, 0.25 * 2 ** (job.attempts - 2))
            await self._save(job, status="UNKNOWN", error=error.code, wait_minutes=wait)
            self._announce(job.id, job.key)
        except CityError as error:
            if error.code in NOT_YET:
                await self._save(job, status=job.status, error=error.code, wait_minutes=0.25)
            else:
                await self._fail(job, error.code)
        else:
            await self._mark_started(job, started)

    async def _mark_started(self, job: Job, started: StartedAction) -> None:
        """The city has it. Our next turn is when the result is a city minute late."""
        late = job.clock.real_time_at(started.ready_at + timedelta(minutes=1))
        async with self._database.transaction() as session:
            await session.execute(
                update(OutboxAction)
                # A very quick result can get here first. Then the row is DONE and stays so.
                .where(OutboxAction.id == job.id, OutboxAction.status.in_(("QUEUED", "UNKNOWN")))
                .values(
                    status="STARTED",
                    city_action_id=started.action_id,
                    ready_at=started.ready_at,
                    error=None,
                    next_attempt_at=func.now() + (late - datetime.now(UTC)),
                )
            )
        log.info("action started", extra=job.log_fields | {"city_action": started.action_id})
        self._inbox_signal.set()  # its result may already be waiting for this

    # --- Settling an unclear action -----------------------------------------------------

    async def _settle(self, job: Job) -> None:
        """Finds out what happened to an unclear action. The steps are in the module docstring."""
        if started := await self._find_in_city_file(job):
            await self._mark_started(job, started)
        elif job.type == FREEZE:
            await self._check_with_bank(job)
        else:
            async with self._database.transaction() as session:
                await session.execute(
                    update(OutboxAction)
                    .where(OutboxAction.id == job.id)
                    .values(attempts=OutboxAction.attempts + 1)
                )
            await self._send(replace(job, attempts=job.attempts + 1))

    async def _find_in_city_file(self, job: Job) -> StartedAction | None:
        """Step 1: the one action the city has and we don't know, if it can only be this one."""
        state = await self._city.run_state(job.run.city_run_id)
        listed = [c["action_ids"] for c in state["cases"] if c["case_id"] == job.city_case_id]
        # Read after the city's list, and in one query: an action that another worker is saving
        # right now then counts either as known or as a rival, never as ours.
        siblings = await self._siblings(job)
        if any(row.city_action_id is None and _may_have_left(row) for row in siblings):
            return None  # a rival: the unknown action could just as well be that one
        known = {row.city_action_id for row in siblings}
        candidates = []
        for action_id in (i for ids in listed for i in ids if i not in known):
            action = await self._city.action(job.run.city_run_id, action_id)
            if action and action["type"] == job.type and _could_be(action, job):
                candidates.append(action)
        if len(candidates) != 1:
            return None
        return StartedAction(candidates[0]["action_id"], to_time(candidates[0]["ready_at"]))

    async def _check_with_bank(self, job: Job) -> None:
        """Step 3: a freeze moves on only when the bank's own list says what happened."""
        prefix = f"{RECHECK}{job.id}:{job.attempts}:"
        async with self._database.transaction() as session:
            checks = (
                await session.scalars(
                    select(OutboxAction)
                    .where(
                        OutboxAction.run_id == job.run.id,
                        OutboxAction.idempotency_key.startswith(prefix, autoescape=True),
                    )
                    .order_by(OutboxAction.created_at)
                )
            ).all()
        if not checks:
            await self._ask_for_list(job, prefix, 1)
            return
        latest = checks[-1]
        if latest.status == "FAILED":
            await self._fail(job, latest.error or "UNCONFIRMED")
        elif latest.status != "DONE" or latest.ready_at is None:
            await self._save(job, wait_minutes=1)
        else:
            request = find_request(
                (latest.result or {}).get("requests", []),
                job.params,
                others=sum(_reached_bank(row, job.params) for row in await self._siblings(job)),
            )
            if request is None:
                log.info("freeze did not happen, sending again", extra=job.log_fields)
                await self._save(job, status="QUEUED")
            elif request["status"] == "PENDING":
                ready = to_time(request["sent_at"]) + timedelta(minutes=USUAL_FREEZE_MINUTES)
                look_again = max(ready, latest.ready_at + timedelta(minutes=1))
                wait = (look_again - job.clock.now()).total_seconds() / 60
                if wait > 0:
                    await self._save(job, wait_minutes=wait)
                else:
                    await self._ask_for_list(job, prefix, len(checks) + 1)
            else:
                await self._adopt(job, request)

    async def _ask_for_list(self, job: Job, prefix: str, number: int) -> None:
        """Puts our own question to the banks in the outbox, and lets the freeze wait for it."""
        # The list's result wakes this row, and the wait is only a fallback. It is saved first:
        # the other way round, it could overwrite the wake-up of a very quick list.
        await self._save(job, wait_minutes=5)
        async with self._database.transaction() as session:
            await session.execute(
                insert(OutboxAction)
                .values(
                    run_id=job.run.id,
                    case_id=job.case_id,
                    type=LIST,
                    params={},
                    idempotency_key=f"{prefix}{number}",
                )
                .on_conflict_do_nothing()
            )

    async def _adopt(self, job: Job, request: dict[str, Any]) -> None:
        """The bank's own record of our request is as good as the result we never received."""
        result = {field: request[field] for field in ANSWER_FIELDS if field in request}
        if await self._save(job, status="DONE", result=result):
            log.info("result found in the bank's list", extra=job.log_fields)
            self._announce(job.id)

    async def _siblings(self, job: Job) -> Sequence[OutboxAction]:
        """Our other actions of this type in this case, as they were at one moment."""
        async with self._database.transaction() as session:
            rows = await session.scalars(
                select(OutboxAction).where(
                    OutboxAction.case_id == job.case_id,
                    OutboxAction.type == job.type,
                    OutboxAction.id != job.id,
                )
            )
            return rows.all()

    # --- Results ------------------------------------------------------------------------

    async def _collect(self, job: Job) -> None:
        """Safety net: the result is a city minute late, so ask for it."""
        assert job.city_action_id is not None  # a STARTED row always has one
        action = await self._city.action(job.run.city_run_id, job.city_action_id)
        if action is None or action["result"] is None:
            await self._save(job, wait_minutes=1)
            return
        async with self._database.transaction() as session:
            await record_result(session, job.run, job.city_action_id, action["result"])
        log.warning("result fetched, its event never came", extra=job.log_fields)
        self._announce(job.id, job.key)

    async def match_result(self, run: Run, city_action_id: str, result: dict[str, Any]) -> bool:
        """Finds the row of a result whose action id we never learned, and writes the id down.

        True = the row is known now, so `record_result` will find it. False = it can't be
        told yet; the event waits and asks again.
        """
        action = await self._city.action(run.city_run_id, city_action_id)
        if action is None:
            return False
        async with self._database.transaction() as session:
            rows = (
                await session.scalars(
                    select(OutboxAction)
                    .join(Case)
                    .where(
                        OutboxAction.run_id == run.id,
                        Case.city_case_id == action["case_id"],
                        OutboxAction.type == action["type"],
                        OutboxAction.city_action_id.is_(None),
                        OutboxAction.status.in_(("QUEUED", "UNKNOWN", "DONE")),
                    )
                    .with_for_update(of=OutboxAction)
                )
            ).all()
            # A row whose result we read from the bank's list, now confirmed by the event.
            same_answer = [row for row in rows if row.result and _same_answer(row.result, result)]
            waiting = [row for row in rows if row.status != "DONE" and _may_have_left(row)]
            match = same_answer if len(same_answer) == 1 else waiting
            if len(match) != 1:
                return False
            match[0].city_action_id = city_action_id
            match[0].ready_at = to_time(action["ready_at"])
            return True

    # --- Writing down what we learned ---------------------------------------------------

    async def _save(
        self,
        job: Job,
        *,
        status: str | None = None,
        error: str | None = None,
        result: dict[str, Any] | None = None,
        wait_minutes: float = 0.0,
    ) -> bool:
        """Updates the row if its result has not arrived meanwhile. False = it has."""
        values: dict[str, Any] = {
            "next_attempt_at": func.now() + job.clock.real_duration(wait_minutes)
        }
        if status:
            values["status"] = status
        if error:
            values["error"] = error
        if result:
            values |= {"result": mask_json(result), "error": None}
        async with self._database.transaction() as session:
            saved = await session.execute(
                update(OutboxAction)
                .where(OutboxAction.id == job.id, OutboxAction.status.in_(OPEN))
                .values(values)
                .returning(OutboxAction.id)
            )
            return saved.first() is not None

    async def _fail(self, job: Job, code: str) -> None:
        """The city will never accept this one. The workflow decides what to do instead."""
        log.warning("action refused", extra=job.log_fields | {"code": code})
        if await self._save(job, status="FAILED", error=code):
            if job.type == LIST:
                await self._wake_parent(job.key)
            self._announce(job.id, job.key)

    async def _wake_parent(self, key: str) -> None:
        """`wake_parent` in a transaction of its own."""
        async with self._database.transaction() as session:
            await wake_parent(session, key)

    def _announce(self, action_id: uuid.UUID, key: str = "") -> None:
        """Tells the workflow in the background that this action needs a look."""
        if not key.startswith(RECHECK):  # our own question, not the workflow's
            self._announcements.start(uuid.uuid4(), self._tell_workflow(action_id))

    async def _tell_workflow(self, action_id: uuid.UUID) -> None:
        """Calls the workflow, a few times if it fails. Its regular tick is the last resort."""
        for attempt in range(1, ANNOUNCE_TRIES + 1):
            try:
                await self._on_action_changed(action_id)
                return
            except Exception:
                log.exception(
                    "workflow did not take the news",
                    extra={"action": str(action_id), "attempt": attempt},
                )
                await asyncio.sleep(attempt)


async def record_result(
    session: AsyncSession, run: Run, city_action_id: str, result: dict[str, Any]
) -> OutboxAction | None:
    """Marks the action DONE with its result. None = we don't know this action (yet).

    Safe to repeat: the first result stays.
    """
    row = await session.scalar(
        select(OutboxAction)
        .where(OutboxAction.run_id == run.id, OutboxAction.city_action_id == city_action_id)
        .with_for_update()
    )
    if row is None or row.status == "DONE":
        return row
    row.status = "DONE"
    row.result = mask_json(result)
    row.error = None
    await session.flush()
    await wake_parent(session, row.idempotency_key)
    return row


async def wake_parent(session: AsyncSession, key: str) -> None:
    """When one of our own lists is finished, the freeze it was asked for goes on."""
    if key.startswith(RECHECK):
        parent = uuid.UUID(key.removeprefix(RECHECK).split(":")[0])
        await session.execute(
            update(OutboxAction)
            .where(OutboxAction.id == parent, OutboxAction.status == "UNKNOWN")
            .values(next_attempt_at=func.now())
        )


def find_request(
    requests: Sequence[dict[str, Any]], params: dict[str, Any], others: int = 0
) -> dict[str, Any] | None:
    """Our freeze in the bank's list, or None when the bank never received it.

    `others` counts our other requests for the same account, amount and basis that
    certainly reached the bank. Only an entry beyond those can be the one we look for.
    """
    alike = [r for r in requests if all(r[f] == params.get(f) for f in SAME_REQUEST)]
    alike.sort(key=lambda request: to_time(request["sent_at"]))
    return alike[-1] if len(alike) > others else None


async def _give_up_in_ended_runs(session: AsyncSession) -> None:
    """An action of a run that is over can't happen any more, so it must not stay open."""
    ended = select(Run.id).where(Run.status == "ENDED")
    await session.execute(
        update(OutboxAction)
        .where(OutboxAction.status.in_(OPEN), OutboxAction.run_id.in_(ended))
        .values(status="FAILED", error="RUN_FINISHED")
        .execution_options(synchronize_session=False)
    )


def _may_have_left(row: OutboxAction) -> bool:
    """Could the city have this action? Only a QUEUED row that is not being sent is certain."""
    return row.status != "QUEUED" or row.error == SENDING


def _reached_bank(row: OutboxAction, params: dict[str, Any]) -> bool:
    """Is this another request for the same freeze, which the bank certainly received?"""
    alike = all(row.params.get(field) == params.get(field) for field in SAME_REQUEST)
    return alike and (row.city_action_id is not None or row.status == "DONE")


def _could_be(action: dict[str, Any], job: Job) -> bool:
    """An action that started before we decided on this one is a leftover of another."""
    decided = job.clock.city_time_at(job.created_at)
    return to_time(action["started_at"]) >= decided - CLOCK_TOLERANCE


def _same_answer(mine: dict[str, Any], theirs: dict[str, Any]) -> bool:
    """Do two results say the same about the same freeze?"""
    return all(mine.get(field) == theirs.get(field) for field in ("status", "freeze_id", "reason"))
