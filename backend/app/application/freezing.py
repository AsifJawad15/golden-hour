"""Place, keep and lift freezes, the way each bank allows it.

Every function compares what should be frozen with what already is, or was already asked,
and asks a bank only for the difference. That makes each of them safe to call on every look.
"""

from dataclasses import replace
from datetime import datetime, timedelta

from app.application.asking import ask, ask_for_statement
from app.application.case_desk import CaseDesk, CaseFile
from app.application.investigation import Picture
from app.application.record import rule_sentence
from app.application.wording import taka
from app.domain.models import (
    Assessment,
    Band,
    Bank,
    CallerInfo,
    EvidenceItem,
    EvidenceKind,
    FreezeKind,
    Rulebook,
)
from app.domain.rulebook import (
    FreezeRequest,
    NextStep,
    after_rejection,
    plan_confirm,
    plan_freeze,
    plan_release,
    resolve_rulebook,
)
from app.infrastructure.db.tables import FreezeRecord, OutboxAction

# Renew early: a request takes 6 minutes, and a bank's system can end a temporary freeze
# sooner than its paper says. Asking again costs nothing, losing the freeze costs the money.
RENEW_AFTER = 0.3  # share of the written lifetime
SHORTEST_WATCH, LONGEST_WATCH = 5, 30  # city minutes, the limits of WATCH_ACCOUNT
TOO_SMALL = 500  # Taka. Freezing less harms more than it saves
MAX_REFUSALS = 4
MAX_LIFTS = 3
FREEZE_TAKES = timedelta(minutes=6)


class Freezer:
    """Does everything about the freezes of one theft case."""

    def __init__(self, desk: CaseDesk) -> None:
        self.desk = desk

    async def work(self, file: CaseFile, picture: Picture) -> None:
        """Protect the stolen money, keep what we hold, and undo what was wrong."""
        # The largest sum first: when money is scattered, requests wait in line for the banks.
        resting = picture.trace.resting
        for account_id in sorted(picture.suspects, key=lambda a: -resting.get(a, 0)):
            await self._watch(file, picture, account_id)
            await self._freeze(file, picture, account_id)
        for freeze in file.holding():
            await self._keep(file, picture, freeze)
        await self.lift_mistakes(file, picture)

    def still_open(self, file: CaseFile, picture: Picture) -> bool:
        """Is there stolen money that we could still protect?"""
        return any(
            self._unprotected(file, picture, account_id) >= TOO_SMALL
            and not self._gave_up(file, account_id)
            for account_id in picture.suspects
        )

    # --- Watching ------------------------------------------------------------------------

    async def _watch(self, file: CaseFile, picture: Picture, account_id: str) -> None:
        """Ask the bank to tell us about every transfer on this account."""
        account = picture.accounts[account_id]
        if not account.connected or file.run.ends_at is None:
            return  # only connected banks can tell us; the others we look up again ourselves
        earlier = file.actions_of("WATCH_ACCOUNT", account_id=account_id)
        if earlier and not self._watch_is_over(file, earlier[-1]):
            return
        left = int((file.run.ends_at - file.now).total_seconds() // 60)
        if left >= SHORTEST_WATCH:
            await file.act(
                "WATCH_ACCOUNT",
                {"account_id": account_id, "minutes": min(left, LONGEST_WATCH)},
                key=f"watch:{account_id}:{len(earlier)}",
                title=f"Asked to hear about every transfer on {account_id}",
                reason="If the money moves on, we must follow it at once.",
                bank=account.bank,
            )

    @staticmethod
    def _watch_is_over(file: CaseFile, watch: OutboxAction) -> bool:
        """A watch ends by itself after its minutes. Then we need a new one."""
        if watch.status != "DONE":
            return False
        return file.now >= datetime.fromisoformat((watch.result or {})["ends_at"])

    # --- Freezing --------------------------------------------------------------------------

    async def _freeze(self, file: CaseFile, picture: Picture, account_id: str) -> None:
        """Freeze the stolen money in one account, the way its bank allows it."""
        waiting = [
            a
            for kind in ("REQUEST_FREEZE", "ESCALATE")
            for a in file.live(kind, account_id=account_id)
        ]
        # A list covers the whole case, but only the account we asked it for waits. The outbox
        # also asks for lists, to settle one unclear request. That one is waiting already.
        asked = _list_key(account_id)
        waiting += [a for a in file.live("LIST_REQUESTS") if a.idempotency_key.endswith(asked)]
        needed = self._unprotected(file, picture, account_id)
        too_late = file.run.ends_at and file.now + FREEZE_TAKES > file.run.ends_at
        if waiting or needed < TOO_SMALL or too_late:
            return
        if await self._asked_what_the_bank_has(file, account_id) or self._gave_up(file, account_id):
            return
        if any(f.kind == "TEMPORARY" for f in file.holding(account_id)):
            return  # asking again would only renew the one we have; confirm that one first

        bank = picture.accounts[account_id].bank
        rulebook = await self._rulebook(file, picture, bank)
        refused = self._approval_refused(file, account_id)
        if refused and rulebook.permanent and rulebook.permanent.approval_above:
            needed = min(needed, rulebook.permanent.approval_above)
        made = file.actions_of("REQUEST_FREEZE", account_id=account_id)
        plan = plan_freeze(
            rulebook,
            account_id,
            needed,
            file.now,
            self._evidence_for(file, account_id),
            requests_already_made=sum(
                1 for a in made if (a.result or {}).get("status") == "ACCEPTED"
            ),
        )
        documents = [plan.rule.basis] if plan.rule else []
        if file.state.is_news(f"rule:{account_id}", f"{documents}:{needed}:{plan.explanation}"):
            file.note(
                "RULE",
                f"Checked what {bank} needs for a freeze of {taka(needed)}",
                reason=rule_sentence(rulebook, plan.explanation),
                result=plan.blocked or "",
                status="FAILED" if plan.blocked else "OK",
                bank=bank,
                documents=documents,
            )
        if plan.rule and plan.rule.lasts_minutes:
            file.state.noted[f"lasts:{plan.rule.basis}"] = str(plan.rule.lasts_minutes)
        for info in plan.ask:
            await self._ask_for_bank(file, info, bank)
        if plan.needs_approval and not refused:
            await self._ask_approval(file, picture, account_id, needed, plan.explanation, documents)
        seen = picture.assessments[account_id]
        for i, planned in enumerate(plan.requests):
            request = await self._after_refusals(file, picture, account_id, planned)
            if request is None:
                return
            await self._request(
                file,
                account_id,
                bank,
                request,
                key=f"freeze:{account_id}:{len(made) + i}",
                title=f"Asked {bank} to freeze {taka(request.amount)} in {account_id}",
                reason=_why_freeze(seen),
                unsure=list(seen.unsure) if seen.band == Band.MIDDLE else [],
            )

    async def _after_refusals(
        self, file: CaseFile, picture: Picture, account_id: str, request: FreezeRequest
    ) -> FreezeRequest | None:
        """Change a request by what the bank answered before. None while something is missing.

        A document may say one thing and the bank another. Then the bank is right, and the
        same request again would only be refused again.
        """
        bank = picture.accounts[account_id].bank
        held = self._evidence_for(file, account_id)
        proof = list(request.evidence)
        channel = request.channel
        for step in {after_rejection(reason) for reason in _refusals(file, account_id)}:
            if step == NextStep.ASK_FOR_POLICE_REPORT:
                reports = _ids(held, EvidenceKind.FILE, CallerInfo.POLICE_REPORT)
                if not reports:
                    await self._ask_for_bank(file, CallerInfo.POLICE_REPORT, bank)
                    return None
                proof += reports
            elif step == NextStep.ASK_FOR_EVIDENCE:
                said = _ids(held, EvidenceKind.STATEMENT)
                if not said:
                    await ask_for_statement(file, f"{bank} wants more proof.")
                proof += said[-1:] + _ids(held, EvidenceKind.ACCOUNT_CHECK)
            elif step == NextStep.SPLIT_OR_ESCALATE:
                approvals = _ids(held, EvidenceKind.APPROVAL)
                if not approvals and not self._approval_refused(file, account_id):
                    why = f"{bank} says the amount is over its limit for one request."
                    await self._ask_approval(
                        file, picture, account_id, request.amount, why, [request.basis]
                    )
                    return None
                proof += approvals
            elif step == NextStep.SWITCH_CHANNEL and channel == _last_channel(file, account_id):
                channel = None if channel else "NIGHT"
        changed = replace(request, evidence=tuple(dict.fromkeys(proof)), channel=channel)
        return None if _was_refused(file, account_id, changed) else changed

    async def _request(
        self,
        file: CaseFile,
        account_id: str,
        bank: str,
        request: FreezeRequest,
        *,
        key: str,
        title: str,
        reason: str,
        unsure: list[str] | None = None,
    ) -> None:
        """Send one freeze request to the outbox."""
        params = {
            "account_id": account_id,
            "amount": request.amount,
            "basis": request.basis,
            "evidence": list(request.evidence),
        }
        if request.channel:
            params["channel"] = request.channel
        await file.act(
            "REQUEST_FREEZE",
            params,
            key=key,
            title=title,
            reason=reason,
            bank=bank,
            documents=[request.basis],
            evidence=list(request.evidence),
            unsure=unsure or [],
        )

    async def _ask_approval(
        self,
        file: CaseFile,
        picture: Picture,
        account_id: str,
        amount: int,
        why: str,
        documents: list[str],
    ) -> None:
        """Ask the bank's manager to approve an amount above the desk's own limit."""
        bank = picture.accounts[account_id].bank
        await file.act(
            "ESCALATE",
            {
                "account_id": account_id,
                "amount": amount,
                "evidence": [h.transfer.ref for h in picture.arrivals(account_id)],
            },
            key=f"escalate:{account_id}:{amount}",
            title=f"Asked {bank} to approve a freeze of {taka(amount)}",
            reason=why,
            bank=bank,
            documents=documents,
        )

    @staticmethod
    def _approval_refused(file: CaseFile, account_id: str) -> bool:
        """Did the bank's manager say no? Then only the desk's own limit is left."""
        return any(
            (a.result or {}).get("status") == "REFUSED"
            for a in file.actions_of("ESCALATE", account_id=account_id)
        )

    def _unprotected(self, file: CaseFile, picture: Picture, account_id: str) -> int:
        """Stolen money in the account that no freeze holds yet, as far as it is still there."""
        # Somebody looked closely and gave this money back, so it is never frozen again. Other
        # stolen money that reached the same account still is.
        given_back = sum(
            f.amount for f in file.freezes if f.account_id == account_id and f.status == "RELEASED"
        )
        resting = picture.trace.resting.get(account_id, 0)
        needed = resting - given_back - sum(f.amount for f in file.holding(account_id))
        account = picture.accounts[account_id]
        if account.balance is not None:
            frozen = sum(f.amount for f in account.freezes if f.status in ("ACTIVE", "STARTING"))
            needed = min(needed, account.balance - frozen)
        return max(needed, 0)

    def _gave_up(self, file: CaseFile, account_id: str) -> bool:
        """True when the bank refused too often, or for a reason that won't change."""
        refusals = _refusals(file, account_id)
        if not refusals:
            return False
        final = (NextStep.STOP, NextStep.CHECK_EXISTING)
        return len(refusals) >= MAX_REFUSALS or after_rejection(refusals[-1]) in final

    async def _asked_what_the_bank_has(self, file: CaseFile, account_id: str) -> bool:
        """The bank says it already has a request for this account. Look at its list once."""
        refusals = _refusals(file, account_id)
        if not refusals or after_rejection(refusals[-1]) != NextStep.CHECK_EXISTING:
            return False
        return await file.act(
            "LIST_REQUESTS",
            {},
            key=_list_key(account_id),
            title="Asked the banks which freeze requests they have for this case",
            reason="A bank says it already has one for this account.",
        )

    def _evidence_for(self, file: CaseFile, account_id: str) -> list[EvidenceItem]:
        """Evidence about this account, plus what the callers said and sent."""
        return [e for e in file.evidence_items() if e.account_id in (None, account_id)]

    async def _ask_for_bank(self, file: CaseFile, info: CallerInfo, bank: str) -> None:
        """Ask the caller for something a bank's rule needs."""
        if info == CallerInfo.HOW_IT_HAPPENED:
            await ask_for_statement(file, f"{bank} needs the caller's statement.")
        else:
            await ask(file, info, f"{bank}'s rule needs it.")

    async def _rulebook(self, file: CaseFile, picture: Picture, bank: str) -> Rulebook:
        """The rules of a bank, also when the money trail no longer leads there."""
        if Bank(bank) not in picture.rulebooks:
            policies = await self.desk.library.policies(file.run.id)
            picture.rulebooks[Bank(bank)] = resolve_rulebook(Bank(bank), policies, file.now)
        return picture.rulebooks[Bank(bank)]

    # --- Keeping ------------------------------------------------------------------------------

    @staticmethod
    def sync(file: CaseFile, picture: Picture) -> None:
        """The bank's own record of a freeze beats ours. An event may have been missed."""
        for freeze in file.freezes:
            account = picture.accounts.get(freeze.account_id)
            for known in account.freezes if account else ():
                if known.freeze_id == freeze.freeze_id:
                    freeze.status, freeze.kind = known.status, known.kind

    async def _keep(self, file: CaseFile, picture: Picture, freeze: FreezeRecord) -> None:
        """Confirm a temporary freeze, or one under review, before it ends."""
        if freeze.kind == "PERMANENT" and freeze.status != "UNDER_REVIEW":
            return
        if _is_wrong(picture, freeze) or file.live("CONFIRM_FREEZE", freeze_id=freeze.freeze_id):
            return
        plan = plan_confirm(
            await self._rulebook(file, picture, freeze.bank),
            freeze.account_id,
            freeze.amount,
            self._evidence_for(file, freeze.account_id),
            kind=FreezeKind(freeze.kind),
        )
        # Counted anew after a change of rules: what was refused before may be right now.
        version = f"confirm:{freeze.freeze_id}:{file.state.rule_changes}:"
        tries = [
            a
            for a in file.actions_of("CONFIRM_FREEZE", freeze_id=freeze.freeze_id)
            if version in a.idempotency_key
        ]
        refused = any(
            (a.result or {}).get("status") == "REJECTED"
            and a.params["basis"] == plan.basis
            and set(a.params["evidence"]) == set(plan.evidence)
            for a in tries
        )
        if plan.ready and not refused and len(tries) < MAX_REFUSALS:
            await file.act(
                "CONFIRM_FREEZE",
                {
                    "freeze_id": freeze.freeze_id,
                    "basis": plan.basis,
                    "evidence": list(plan.evidence),
                },
                key=f"{version}{len(tries)}",
                title=f"Asked {freeze.bank} to make the freeze on {freeze.account_id} permanent",
                reason=plan.explanation,
                bank=freeze.bank,
                documents=[plan.basis] if plan.basis else [],
                evidence=list(plan.evidence),
            )
            return
        for info in plan.ask:
            await self._ask_for_bank(file, info, freeze.bank)
        if plan.needs_approval and not self._approval_refused(file, freeze.account_id):
            documents = [plan.basis] if plan.basis else []
            await self._ask_approval(
                file, picture, freeze.account_id, freeze.amount, plan.explanation, documents
            )
        await self._renew(file, picture, freeze)

    async def _renew(self, file: CaseFile, picture: Picture, freeze: FreezeRecord) -> None:
        """Buy time for the missing proof, where the bank's rule allows it."""
        life = int(file.state.noted.get(f"life:{freeze.freeze_id}", 0))
        if freeze.expires_at is None or not life:
            return
        renew_from = freeze.expires_at - timedelta(minutes=life * (1 - RENEW_AFTER))
        if file.now < renew_from:
            next_look = datetime.fromisoformat(file.state.next_check_at)
            first = min(next_look, renew_from.astimezone(next_look.tzinfo))
            file.state.next_check_at = first.isoformat()
            return
        if file.live("REQUEST_FREEZE", account_id=freeze.account_id):
            return
        plan = plan_freeze(
            await self._rulebook(file, picture, freeze.bank),
            freeze.account_id,
            freeze.amount,
            file.now,
            self._evidence_for(file, freeze.account_id),
            renewing=True,
        )
        for request in plan.requests[:1]:
            await self._request(
                file,
                freeze.account_id,
                freeze.bank,
                request,
                key=f"renew:{freeze.freeze_id}:{freeze.expires_at:%H%M}",
                title=f"Asked {freeze.bank} to extend the temporary freeze on {freeze.account_id}",
                reason="The proof for a permanent freeze hasn't arrived yet.",
            )

    # --- Lifting ---------------------------------------------------------------------------------

    async def lift_mistakes(self, file: CaseFile, picture: Picture) -> None:
        """New evidence can show that we froze an honest person's money. Undo it ourselves."""
        for freeze in file.holding():
            tries = file.actions_of("RELEASE_FREEZE", freeze_id=freeze.freeze_id)
            busy = file.live("RELEASE_FREEZE", freeze_id=freeze.freeze_id)
            if not _is_wrong(picture, freeze) or busy or len(tries) >= MAX_LIFTS:
                continue
            rulebook = await self._rulebook(file, picture, freeze.bank)
            evidence = self._evidence_for(file, freeze.account_id)
            # The owner didn't write to us, so the only statement we have is the caller's.
            plan = plan_release(rulebook, freeze.account_id, evidence, any_statement=True)
            await file.act(
                "RELEASE_FREEZE",
                {
                    "freeze_id": freeze.freeze_id,
                    "reason": "New evidence shows that this money is not stolen.",
                    "evidence": list(plan.evidence),
                },
                key=f"lift:{freeze.freeze_id}:{len(tries)}",
                title=f"Lifting our own freeze on {freeze.account_id}",
                reason="The evidence now speaks against a theft. " + plan.explanation,
                bank=freeze.bank,
                documents=[rulebook.release.basis] if rulebook.release else [],
                evidence=list(plan.evidence),
            )


def _list_key(account_id: str) -> str:
    """The key of our question what the banks have for this account."""
    return f"list:{account_id}"


def _is_wrong(picture: Picture, freeze: FreezeRecord) -> bool:
    """Do we hold money that we no longer believe is stolen?

    An account can also drop out of the trail, when an account before it turns out honest.
    """
    seen = picture.assessments.get(freeze.account_id)
    return not picture.check.actionable or seen is None or seen.band == Band.LOW


def _refusals(file: CaseFile, account_id: str) -> list[str]:
    """Why the bank refused our freeze requests for this account, oldest first."""
    return [
        a.result["reason"]
        for a in file.actions_of("REQUEST_FREEZE", account_id=account_id)
        if (a.result or {}).get("status") == "REJECTED"
    ]


def _was_refused(file: CaseFile, account_id: str, request: FreezeRequest) -> bool:
    """Did the bank already refuse exactly this request?"""
    return any(
        (a.result or {}).get("status") == "REJECTED"
        and a.params["amount"] == request.amount
        and a.params["basis"] == request.basis
        and set(a.params["evidence"]) == set(request.evidence)
        and a.params.get("channel") == request.channel
        for a in file.actions_of("REQUEST_FREEZE", account_id=account_id)
    )


def _last_channel(file: CaseFile, account_id: str) -> str | None:
    """The channel of our latest request for this account."""
    return file.actions_of("REQUEST_FREEZE", account_id=account_id)[-1].params.get("channel")


def _ids(
    evidence: list[EvidenceItem], kind: EvidenceKind, info: CallerInfo | None = None
) -> list[str]:
    """The ids of all evidence of one kind, oldest first."""
    return [e.evidence_id for e in evidence if e.kind == kind and info in (None, e.info)]


def _why_freeze(seen: Assessment) -> str:
    """The reason for a freeze in one sentence, honest about how sure we are."""
    if seen.band == Band.HIGH:
        return f"Strong evidence (score {seen.score}) that this money is stolen."
    return (
        f"Not sure (score {seen.score}), but waiting could lose the money and a freeze "
        "can be undone. We keep checking and lift it if we were wrong."
    )
