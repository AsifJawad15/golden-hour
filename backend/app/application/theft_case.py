"""The theft workflow: find the payment, follow the money, freeze it, confirm, close.

`look` is called whenever something happened, and also every two city minutes. It never
assumes which step comes next. It compares what the facts call for with what has already
been asked of the banks and callers, and adds only what is missing.
"""

from dataclasses import replace
from datetime import datetime, timedelta

from app.application import closing
from app.application.asking import ask, ask_for_statement, waiting_for
from app.application.case_desk import CaseDesk, CaseFile
from app.application.codec import claim_from_json
from app.application.investigation import Picture, investigate
from app.application.record import record_picture, rule_sentence
from app.application.results import digest
from app.application.wording import taka, to_caller
from app.domain.models import (
    CASH,
    Assessment,
    Band,
    Caller,
    CallerInfo,
    Claim,
    EvidenceItem,
    EvidenceKind,
    FreezeKind,
    Intent,
    Outcome,
    StoryType,
    Transfer,
)
from app.domain.report_check import (
    check_report,
    find_disputed_transfer,
    find_related_payments,
)
from app.domain.rulebook import (
    NextStep,
    after_rejection,
    plan_confirm,
    plan_freeze,
    plan_release,
)
from app.infrastructure.db.tables import FreezeRecord, OutboxAction

LOOK_AGAIN = timedelta(minutes=2)
# Stay open a while after everything is frozen: a bank can change its rule and put the
# freeze under review, or another relative can write, and a closed case can't be reopened.
LINGER = timedelta(minutes=15)
CLOSE_BEFORE_END = timedelta(minutes=3)
# Renew early: a request takes 6 minutes, and a bank's system can end a temporary freeze
# sooner than its paper says. Asking again costs nothing, losing the freeze costs the money.
RENEW_AFTER = 0.3  # share of the written lifetime
SHORTEST_WATCH, LONGEST_WATCH = 5, 30  # city minutes, the limits of WATCH_ACCOUNT
TOO_SMALL = 500  # Taka. Freezing less harms more than it saves
MAX_REFUSALS = 4


class TheftCase:
    """Runs a theft report from the first message to the closed case."""

    def __init__(self, desk: CaseDesk) -> None:
        self.desk = desk

    async def look(self, file: CaseFile) -> None:
        """Compare what the facts call for with what was already asked, and add what is missing."""
        if file.closed:
            return
        await digest(self.desk, file)
        file.state.next_check_at = (file.now + LOOK_AGAIN).isoformat()
        disputed = await self._disputed(file)
        if not disputed:
            await self._without_payment(file)
            return

        picture = await self._investigate(file, disputed)
        self._sync_freezes(file, picture)
        await record_picture(file, picture)
        if not picture.check.actionable or not picture.suspects:
            await self._reject(file, picture)
            return

        # A statement is asked for at once: three banks may need it, and it takes 5 minutes.
        await ask_for_statement(file, "Some banks need the caller's statement for a freeze.")
        for account_id in picture.suspects:
            await self._watch(file, picture, account_id)
            await self._freeze(file, picture, account_id)
        for freeze in file.holding():
            await self._keep(file, picture, freeze)
        await self._lift_mistakes(file, picture)
        file.case.frozen_amount = sum(f.amount for f in file.holding())
        await self._close_when_done(file, picture)

    # --- 1. Which payment? ----------------------------------------------------------

    async def _disputed(self, file: CaseFile) -> list[Transfer]:
        """The stolen payments of this case, looked up at the bank."""
        if not file.state.disputed:
            await self._find_payment(file)
        found = [await file.records.transfer(ref) for ref in file.state.disputed]
        return [t for t in found if t is not None]

    async def _find_payment(self, file: CaseFile) -> None:
        """Find the payment the caller means, or ask for the one thing that would settle it."""
        for message, claim in file.claims():
            claim = self._with_answers(file, claim)
            named = message.transfer_ref or next(iter(claim.transfer_refs), None)
            named = named or next(iter(file.state.file_refs), None)
            histories = {
                a: await file.records.history(a, fresh=True)
                for a in {*message.customer_accounts, *claim.account_ids}
                if await file.records.account(a)
            }
            pick = find_disputed_transfer(
                claim, named, histories, file.state.file_refs, file.state.file_amounts
            )
            ref = pick.ref
            if ref is None and named and await file.records.transfer(named):
                ref = named  # a relative may name a payment from an account that isn't theirs
            if ref:
                await self._take_payment(file, claim, ref, pick.why)
                return
            if pick.ask:
                await ask(file, pick.ask, pick.why, message.city_message_id)

    @staticmethod
    def _with_answers(file: CaseFile, claim: Claim) -> Claim:
        """Add the amounts and people that the caller told us when we asked."""
        for row in file.evidence:
            if row.facts.get("claim") and row.info != CallerInfo.HOW_IT_HAPPENED:
                told = claim_from_json(row.facts["claim"])
                claim = replace(
                    claim,
                    amounts=tuple(dict.fromkeys([*claim.amounts, *told.amounts])),
                    recipient=claim.recipient or told.recipient,
                    claimed_time=claim.claimed_time or told.claimed_time,
                )
        return claim

    async def _take_payment(self, file: CaseFile, claim: Claim, ref: str, why: str) -> None:
        """Settle on a payment, and look for others that belong to the same theft."""
        transfer = await file.records.transfer(ref)
        if transfer is None:
            return
        file.state.disputed = [ref]
        history = await file.records.history(transfer.from_account, fresh=True)
        related = find_related_payments(transfer, claim, history)
        file.state.disputed += [r for r in related if r not in file.state.disputed]
        file.case.disputed_transfer = ref
        file.case.victim_account = transfer.from_account
        file.note(
            "LOOKUP",
            f"Found the payment: {taka(transfer.amount)} at {transfer.at:%H:%M}",
            detail=f"{transfer.from_account} to {transfer.to_account}.",
            reason=why,
            bank=transfer.from_bank,
            evidence=[ref],
        )
        if related:
            file.note(
                "LOOKUP",
                f"{len(related)} more payment(s) belong to the same theft",
                reason="They left the same account within minutes, to accounts never paid before.",
                bank=transfer.from_bank,
                evidence=list(related),
            )

    async def _without_payment(self, file: CaseFile) -> None:
        """Nothing in the records fits yet. Ask, and be honest when time runs out."""
        questions = (
            CallerInfo.TRANSACTION_ID,
            CallerInfo.AMOUNT_AND_TIME,
            CallerInfo.PAYMENT_PROOF,
        )
        for info in questions:
            asked = file.actions_of("ASK_CALLER", info=info.value)
            if not asked and await ask(
                file, info, "The records don't show which payment is meant."
            ):
                return
            if waiting_for(file, info) and not self._must_close(file):
                return
        language = closing.caller_language(file)
        other = any(c.on_behalf_of_other for _, c in file.claims())
        await closing.close(
            self.desk,
            file,
            Outcome.REJECTED,
            to_caller_text=to_caller("PRIVATE" if other else "NOT_FOUND", language),
            report="No payment in the records fits this report, so nobody's money was touched. "
            "The caller was told how to report it with a transaction id.",
            why="Freezing without a traced payment could hurt an innocent person.",
            unsure=["Which payment the caller means"],
        )

    # --- 2. Is it a theft, and where is the money? -----------------------------------

    async def _investigate(self, file: CaseFile, disputed: list[Transfer]) -> Picture:
        """Check the report, follow the money, and pay for a model's opinion only when in doubt."""
        payer = await file.records.account(disputed[0].from_account)
        history = await file.records.history(disputed[0].from_account)
        claim = self._full_claim(file)
        check = check_report(self._reporter(file, disputed[0]), claim, disputed[0], payer, history)
        if file.state.is_news("check", f"{check.actionable}:{len(check.reasons)}"):
            file.note(
                "ASSESSMENT",
                "The records support the report"
                if check.actionable
                else "The records speak against a theft",
                detail=" ".join(f"{r.text.rstrip('.')} ({r.points:+d})." for r in check.reasons),
                bank=disputed[0].from_bank,
                evidence=[disputed[0].ref],
                unsure=list(check.unsure),
            )
        picture = await investigate(file, self.desk.library, disputed, check)
        if self._needs_opinion(file, picture):
            await self._judge_story(file, picture)
            check = check_report(
                self._reporter(file, disputed[0]),
                self._full_claim(file),
                disputed[0],
                payer,
                history,
            )
            picture = await investigate(file, self.desk.library, disputed, check)
        for account_id, account in picture.accounts.items():
            file.state.noted[f"bank:{account_id}"] = account.bank
        return picture

    def _reporter(self, file: CaseFile, disputed: Transfer) -> Caller:
        """Prefer the account's owner when several people reported the same theft."""
        owner_first = sorted(
            file.messages, key=lambda m: disputed.from_account not in m.customer_accounts
        )
        m = owner_first[0]
        return Caller(m.customer_id, m.customer_name, m.bank, tuple(m.customer_accounts))

    def _full_claim(self, file: CaseFile) -> Claim:
        """The first message, corrected by what the caller told us when asked."""
        claim = file.claims()[0][1]
        for row in file.evidence:
            told = row.facts.get("claim")
            if row.info != CallerInfo.HOW_IT_HAPPENED or not told:
                continue
            answer = claim_from_json(told)
            if claim.story == StoryType.UNKNOWN:
                claim = replace(claim, story=answer.story)
        if file.state.story_type == StoryType.NOT_THEFT:
            claim = replace(claim, intent=Intent.COMMERCIAL_DISPUTE, story=StoryType.NOT_THEFT)
        return claim

    @staticmethod
    def _answer_disagrees(file: CaseFile) -> bool:
        """The later answer sounds like a quarrel, though the first message reported a theft."""
        for row in file.evidence:
            if row.info == CallerInfo.HOW_IT_HAPPENED and row.facts.get("claim"):
                answer = claim_from_json(row.facts["claim"])
                if answer.intent == Intent.COMMERCIAL_DISPUTE:
                    return True
                if answer.story == StoryType.NOT_THEFT:
                    return True
        return False

    def _needs_opinion(self, file: CaseFile, picture: Picture) -> bool:
        """Pay for the model's opinion only when the records alone leave us in the middle."""
        has_statement = any(e.info == CallerInfo.HOW_IT_HAPPENED for e in file.evidence)
        in_doubt = any(a.band == Band.MIDDLE for a in picture.assessments.values())
        doubtful = in_doubt or self._answer_disagrees(file)
        return has_statement and doubtful and not file.state.story_judged

    async def _judge_story(self, file: CaseFile, picture: Picture) -> None:
        """Let the model compare the caller's story with the records. Done once per case."""
        said = [m.text for m in file.messages]
        said += [e.text for e in file.evidence if e.kind == EvidenceKind.STATEMENT and e.text]
        shown = [r.text for r in picture.check.reasons]
        shown += [r.text for seen in picture.assessments.values() for r in seen.reasons]
        opinion = await self.desk.reader.judge_story(
            said, list(dict.fromkeys(shown)), file.context(urgent=True)
        )
        file.state.story_judged = True
        file.state.story_points, file.state.story_why = opinion.points, opinion.why
        if opinion.points < 0:
            file.state.story_type = opinion.story
        file.note(
            "ASSESSMENT",
            "Compared the caller's story with the records",
            detail=opinion.why,
            result=f"Worth {opinion.points:+d} points. It can never decide alone.",
            unsure=list(opinion.unsure),
            data={"read_by": opinion.judged_by},
        )

    async def _reject(self, file: CaseFile, picture: Picture) -> None:
        """The records speak against a theft: undo any freeze, then close."""
        if file.holding():  # we froze before we knew better: undo it first
            await self._lift_mistakes(file, picture)
            if file.live("RELEASE_FREEZE") and not self._must_close(file):
                return
        owner = picture.disputed[0].from_account in file.messages[0].customer_accounts
        reasons = [r.text for r in picture.check.reasons if r.points < 0]
        reasons += [r.text for s in picture.assessments.values() for r in s.reasons if r.points < 0]
        because = " ".join(dict.fromkeys(f"{r.rstrip('.')}." for r in reasons))
        await closing.close(
            self.desk,
            file,
            Outcome.REJECTED,
            to_caller_text=to_caller(
                "NOT_THEFT" if owner else "ON_BEHALF", closing.caller_language(file)
            ),
            report=f"Not treated as a theft. {because} No money was frozen.",
            why="A wrong freeze harms an innocent person, and the records speak against a theft.",
        )

    # --- 3. Act ------------------------------------------------------------------------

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

    async def _freeze(self, file: CaseFile, picture: Picture, account_id: str) -> None:
        """Freeze the stolen money in one account, the way its bank allows it."""
        if file.live("REQUEST_FREEZE", account_id=account_id) or file.live(
            "ESCALATE", account_id=account_id
        ):
            return  # one question to a bank at a time for each account
        account, seen = picture.accounts[account_id], picture.assessments[account_id]
        needed = self._unprotected(file, picture, account_id)
        if needed < TOO_SMALL or self._gave_up(file, account_id):
            return
        rulebook = picture.rulebooks[account.bank]
        refused = [
            a
            for a in file.actions_of("ESCALATE", account_id=account_id)
            if (a.result or {}).get("status") == "REFUSED"
        ]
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
                f"Checked what {account.bank} needs for a freeze of {taka(needed)}",
                reason=rule_sentence(rulebook, plan.explanation),
                result=plan.blocked or "",
                status="FAILED" if plan.blocked else "OK",
                bank=account.bank,
                documents=documents,
            )
        if plan.rule and plan.rule.lasts_minutes:
            file.state.noted[f"lasts:{plan.rule.basis}"] = str(plan.rule.lasts_minutes)
        for info in plan.ask:
            await self._ask_for_bank(file, info, account.bank)
        if plan.needs_approval and not refused:
            await file.act(
                "ESCALATE",
                {
                    "account_id": account_id,
                    "amount": needed,
                    "evidence": [h.transfer.ref for h in picture.arrivals(account_id)],
                },
                key=f"escalate:{account_id}:{needed}",
                title=f"Asked {account.bank} to approve a freeze of {taka(needed)}",
                reason=plan.explanation,
                bank=account.bank,
                documents=documents,
            )
        for i, request in enumerate(plan.requests):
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
                key=f"freeze:{account_id}:{len(made) + i}",
                title=f"Asked {account.bank} to freeze {taka(request.amount)} in {account_id}",
                reason=self._why_freeze(seen),
                bank=account.bank,
                documents=[request.basis],
                evidence=list(request.evidence),
                unsure=list(seen.unsure) if seen.band == Band.MIDDLE else [],
            )

    @staticmethod
    def _why_freeze(seen: Assessment) -> str:
        """The reason for a freeze in one sentence, honest about how sure we are."""
        if seen.band == Band.HIGH:
            return f"Strong evidence (score {seen.score}) that this money is stolen."
        return (
            f"Not sure (score {seen.score}), but waiting could lose the money and a freeze "
            "can be undone. We keep checking and lift it if we were wrong."
        )

    def _unprotected(self, file: CaseFile, picture: Picture, account_id: str) -> int:
        """Stolen money in the account that no freeze holds yet, as far as it is still there."""
        resting = picture.trace.resting.get(account_id, 0)
        covered = sum(f.amount for f in file.holding(account_id))
        needed = resting - covered
        account = picture.accounts[account_id]
        if account.balance is not None:
            frozen = sum(f.amount for f in account.freezes if f.status in ("ACTIVE", "STARTING"))
            needed = min(needed, account.balance - frozen)
        return max(needed, 0)

    def _gave_up(self, file: CaseFile, account_id: str) -> bool:
        """True when the bank refused too often, or for a reason that won't change."""
        refusals = [
            a.result["reason"]
            for a in file.actions_of("REQUEST_FREEZE", account_id=account_id)
            if (a.result or {}).get("status") == "REJECTED"
        ]
        if not refusals:
            return False
        return len(refusals) >= MAX_REFUSALS or after_rejection(refusals[-1]) == NextStep.STOP

    def _evidence_for(self, file: CaseFile, account_id: str) -> list[EvidenceItem]:
        """Evidence about this account, plus what the callers said and sent."""
        return [e for e in file.evidence_items() if e.account_id in (None, account_id)]

    async def _ask_for_bank(self, file: CaseFile, info: CallerInfo, bank: str) -> None:
        """Ask the caller for something a bank's rule needs."""
        if info == CallerInfo.HOW_IT_HAPPENED:
            await ask_for_statement(file, f"{bank} needs the caller's statement.")
        else:
            await ask(file, info, f"{bank}'s rule needs it.")

    # --- 4. Keep it ------------------------------------------------------------------

    @staticmethod
    def _sync_freezes(file: CaseFile, picture: Picture) -> None:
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
        seen = picture.assessments.get(freeze.account_id)
        if seen is None or seen.band == Band.LOW:
            return  # lifted below
        if file.live("CONFIRM_FREEZE", freeze_id=freeze.freeze_id):
            return
        rulebook = picture.rulebooks[picture.accounts[freeze.account_id].bank]
        plan = plan_confirm(
            rulebook,
            freeze.account_id,
            freeze.amount,
            self._evidence_for(file, freeze.account_id),
            kind=FreezeKind(freeze.kind),
        )
        tries = file.actions_of("CONFIRM_FREEZE", freeze_id=freeze.freeze_id)
        if plan.ready and len(tries) < MAX_REFUSALS:
            await file.act(
                "CONFIRM_FREEZE",
                {
                    "freeze_id": freeze.freeze_id,
                    "basis": plan.basis,
                    "evidence": list(plan.evidence),
                },
                key=f"confirm:{freeze.freeze_id}:{file.state.rule_changes}:{len(tries)}",
                title=f"Asked {freeze.bank} to make the freeze on {freeze.account_id} permanent",
                reason=plan.explanation,
                bank=freeze.bank,
                documents=[plan.basis] if plan.basis else [],
                evidence=list(plan.evidence),
            )
            return
        for info in plan.ask:
            await self._ask_for_bank(file, info, freeze.bank)
        await self._renew(file, picture, freeze)

    async def _renew(self, file: CaseFile, picture: Picture, freeze: FreezeRecord) -> None:
        """Buy time for the missing proof, where the bank's rule allows it."""
        life = int(file.state.noted.get(f"life:{freeze.freeze_id}", 0))
        if freeze.expires_at is None or not life:
            return
        renew_from = freeze.expires_at - timedelta(minutes=life * (1 - RENEW_AFTER))
        if file.now < renew_from:
            next_look = datetime.fromisoformat(file.state.next_check_at)
            file.state.next_check_at = min(
                next_look, renew_from.astimezone(next_look.tzinfo)
            ).isoformat()
            return
        if file.live("REQUEST_FREEZE", account_id=freeze.account_id):
            return
        rulebook = picture.rulebooks[picture.accounts[freeze.account_id].bank]
        plan = plan_freeze(
            rulebook,
            freeze.account_id,
            freeze.amount,
            file.now,
            self._evidence_for(file, freeze.account_id),
            renewing=True,
        )
        for request in plan.requests[:1]:
            await file.act(
                "REQUEST_FREEZE",
                {
                    "account_id": freeze.account_id,
                    "amount": request.amount,
                    "basis": request.basis,
                    "evidence": list(request.evidence),
                    **({"channel": request.channel} if request.channel else {}),
                },
                key=f"renew:{freeze.freeze_id}:{freeze.expires_at:%H%M}",
                title=f"Asked {freeze.bank} to extend the temporary freeze on {freeze.account_id}",
                reason="The proof for a permanent freeze hasn't arrived yet.",
                bank=freeze.bank,
                documents=[request.basis],
                evidence=list(request.evidence),
            )

    async def _lift_mistakes(self, file: CaseFile, picture: Picture) -> None:
        """New evidence can show that we froze an honest person's money."""
        for freeze in file.holding():
            seen = picture.assessments.get(freeze.account_id)
            wrong = not picture.check.actionable or (seen is not None and seen.band == Band.LOW)
            if not wrong or file.actions_of("RELEASE_FREEZE", freeze_id=freeze.freeze_id):
                continue
            rulebook = picture.rulebooks[picture.accounts[freeze.account_id].bank]
            plan = plan_release(
                rulebook, freeze.account_id, self._evidence_for(file, freeze.account_id)
            )
            await file.act(
                "RELEASE_FREEZE",
                {
                    "freeze_id": freeze.freeze_id,
                    "reason": "New evidence shows that this money is not stolen.",
                    "evidence": list(plan.evidence),
                },
                key=f"lift:{freeze.freeze_id}",
                title=f"Lifting our own freeze on {freeze.account_id}",
                reason="The evidence now speaks against a theft. " + plan.explanation,
                bank=freeze.bank,
                documents=[rulebook.release.basis] if rulebook.release else [],
                evidence=list(plan.evidence),
            )

    # --- 5. Close --------------------------------------------------------------------

    def _must_close(self, file: CaseFile) -> bool:
        """True in the last three city minutes, when the case can't wait any longer."""
        return bool(file.run.ends_at and file.now >= file.run.ends_at - CLOSE_BEFORE_END)

    async def _close_when_done(self, file: CaseFile, picture: Picture) -> None:
        """Close when nothing is left to do, or when the night ends, with an honest outcome."""
        permanent = sum(
            f.amount for f in file.holding() if f.kind == "PERMANENT" and f.status == "ACTIVE"
        )
        temporary = sum(f.amount for f in file.holding()) - permanent
        waiting = any(
            file.live(kind)
            for kind in ("REQUEST_FREEZE", "CONFIRM_FREEZE", "RELEASE_FREEZE", "ESCALATE")
        )
        still_open = any(
            self._unprotected(file, picture, a) >= TOO_SMALL and not self._gave_up(file, a)
            for a in picture.suspects
        )
        settled = not waiting and not still_open and temporary == 0
        if not settled:
            file.state.settled_at = None
        elif file.state.settled_at is None:
            file.state.settled_at = file.now.isoformat()
        linger = LINGER if permanent else timedelta(0)
        done = settled and file.now >= datetime.fromisoformat(file.state.settled_at) + linger
        if not done and not self._must_close(file):
            return
        outcome = closing.theft_outcome(picture, permanent)
        unsure = list(file.case.unsure)
        if temporary:
            unsure.append(
                f"{taka(temporary)} is held by a temporary freeze that the bank may let go, "
                "because the proof it needs never arrived."
            )
        if waiting:
            unsure.append("A bank had not answered our last request when the case was closed.")
        file.case.unsure = unsure
        await closing.close(
            self.desk,
            file,
            outcome,
            to_caller_text=closing.theft_caller_text(file, picture, outcome, temporary),
            report=closing.theft_report(file, picture, outcome),
            why=self._why_closed(picture, permanent, done),
        )

    @staticmethod
    def _why_closed(picture: Picture, permanent: int, done: bool) -> str:
        """Why we closed now, in one sentence with the amounts."""
        cash = sum(h.stolen_amount for h in picture.trace.hops if h.transfer.to_account == CASH)
        parts = [f"{taka(permanent)} of {taka(picture.stolen)} is frozen for good"]
        if cash:
            parts.append(f"{taka(cash)} was taken out as cash before a freeze could hold it")
        parts.append("nothing is left to do" if done else "the night is ending")
        return "; ".join(parts) + "."
