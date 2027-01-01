"""The theft workflow: find the payment, follow the money, freeze it, confirm, close.

`look` is called whenever something happened, and also every two city minutes. It never
assumes which step comes next. It compares what the facts call for with what has already
been asked of the banks and callers, and adds only what is missing.
"""

from dataclasses import replace
from datetime import datetime, timedelta

from sqlalchemy import func, select

from app.application import closing
from app.application.asking import ask, ask_for_statement, waiting_for
from app.application.case_desk import CaseDesk, CaseFile
from app.application.codec import claim_from_json, claim_to_json
from app.application.freezing import Freezer
from app.application.intake import BY_RULES
from app.application.investigation import Picture, investigate
from app.application.record import record_picture
from app.application.results import (
    BANK_DECISIONS,
    accept_matching_reports,
    digest,
    read_new_files,
    take_in_late_answers,
)
from app.application.wording import taka, to_caller
from app.domain.behaviour import describe_behaviour
from app.domain.models import (
    CASH,
    Band,
    Bank,
    Caller,
    CallerInfo,
    Claim,
    EvidenceKind,
    Intent,
    Outcome,
    StoryType,
    Transfer,
)
from app.domain.report_check import (
    CONFIDENT_READING,
    check_report,
    find_disputed_transfer,
    find_related_payments,
)
from app.domain.signals import MIDDLE_FROM, is_protected
from app.infrastructure.db.tables import Case

LOOK_AGAIN = timedelta(minutes=2)
# A case with frozen money stays open until the night's last minutes. A bank can change its
# rule at any time and put the freeze under review, and a closed case can't confirm it again.
CLOSE_BEFORE_END = timedelta(minutes=3)
LAST_MOMENT = timedelta(minutes=1)  # for a bank's answer that is on its way
READ_AGAIN_TIMES = 5
ALMOST = 12  # points below the middle band that still deserve a closer look
CLEAR_NO = -10  # from here on the model clearly confirms a quarrel the caller described
NO_SIGN_OF_THEFT = (
    "The message sounds like a quarrel over goods. Neither the caller nor the records gave a "
    "sign of a theft."
)


class TheftCase:
    """Runs a theft report from the first message to the closed case."""

    def __init__(self, desk: CaseDesk) -> None:
        self.desk = desk
        self.freezer = Freezer(desk)

    async def look(self, file: CaseFile) -> None:
        """Compare what the facts call for with what was already asked, and add what is missing."""
        if file.closed:
            await take_in_late_answers(self.desk, file)
            return
        await digest(self.desk, file)
        await read_new_files(self.desk, file)
        await self._read_again(file)
        file.state.next_check_at = self._next_look(file).isoformat()
        disputed = await self._disputed(file)
        if file.state.duplicate_of:
            await closing.close_as_duplicate(
                self.desk, file, "Another case of tonight already deals with this payment."
            )
            return
        if not disputed:
            await self._without_payment(file)
            return

        await accept_matching_reports(file)
        picture = await self._investigate(file, disputed)
        self.freezer.sync(file, picture)
        await record_picture(file, picture)
        if not picture.check.actionable or not picture.suspects:
            if picture.check.actionable and await self._hear_the_caller(file, picture):
                return
            await self._reject(file, picture)
            return
        if self._may_be_a_quarrel(file, picture):
            if not await self._wait_for_the_story(file):
                await self._reject(file, picture, NO_SIGN_OF_THEFT)
            return

        # A statement is asked for at once: three banks may need it, and it takes 5 minutes.
        await ask_for_statement(file, "Some banks need the caller's statement for a freeze.")
        await self.freezer.work(file, picture)
        await self._close_when_done(file, picture)

    def _can_read_again(self, file: CaseFile) -> bool:
        """Was the message read by key words only, and may a model still improve on that?"""
        by_rules = file.claims()[0][1].read_by == BY_RULES
        return by_rules and self.desk.reader.has_models and file.state.read_again < READ_AGAIN_TIMES

    @staticmethod
    def _next_look(file: CaseFile) -> datetime:
        """Two minutes from now, or sooner when the time to close comes first.

        The last moment is only a minute long. A look every two minutes could step over it.
        """
        planned = file.now + LOOK_AGAIN
        if file.run.ends_at is None:
            return planned
        closing_times = [file.run.ends_at - m for m in (CLOSE_BEFORE_END, LAST_MOMENT)]
        return min([planned, *(t for t in closing_times if t > file.now)])

    async def _read_again(self, file: CaseFile) -> None:
        """Replace a reading by key words as soon as a model has time for it."""
        if not self._can_read_again(file) or not file.actions:
            return  # the first look never waits for a model: the money is moving
        message = file.claims()[0][0]
        file.state.read_again += 1
        caller = Caller(
            message.customer_id,
            message.customer_name,
            Bank(message.bank),
            tuple(message.customer_accounts),
        )
        better = await self.desk.reader.read_message(
            message.text, caller, message.transfer_ref, file.context(urgent=True)
        )
        if better.read_by == BY_RULES:
            return
        message.claim = claim_to_json(better)
        file.case.summary = better.summary
        file.note(
            "MESSAGE",
            "Read the message again, now with a language model",
            detail=better.summary,
            reason="The first reading used key words only, because no model had time.",
            bank=message.bank,
            data={"read_by": better.read_by},
        )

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
        history = await file.records.history(transfer.from_account, fresh=True)
        related = find_related_payments(transfer, claim, history)
        await self._claim_payments(file, [ref, *related])
        taken = await self._taken_by_other_cases(file)
        if ref in taken:
            file.state.duplicate_of = taken[ref]
            return
        related = tuple(r for r in related if r not in taken)
        file.state.disputed = [ref]
        file.state.disputed += related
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

    async def _claim_payments(self, file: CaseFile, refs: list[str]) -> None:
        """Make other cases wait that look at the same payments in this very moment.

        The lock ends with our transaction. By then our claim on the payments is stored and
        the next case sees it. Sorted, so two cases can't wait for each other.
        """
        for ref in sorted(refs):
            key = func.hashtextextended(f"{file.run.id}:{ref}", 0)
            await file.session.execute(select(func.pg_advisory_xact_lock(key)))

    async def _taken_by_other_cases(self, file: CaseFile) -> dict[str, str]:
        """Payments that another case of this run already deals with, and which case it is.

        Grouping looks at a message when it arrives. A payment can also become known later,
        by an answer or as part of a larger theft, and two cases must never freeze it twice.
        """
        rows = await file.session.execute(
            select(Case.id, Case.state).where(
                Case.run_id == file.run.id, Case.kind == "THEFT", Case.id != file.case.id
            )
        )
        return {ref: str(key) for key, state in rows for ref in state.get("disputed", [])}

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

    @staticmethod
    def _may_be_a_quarrel(file: CaseFile, picture: Picture) -> bool:
        """True while nothing but a first payment speaks for a theft.

        Normally we freeze first and ask later. But a message that sounds like a late parcel
        is no reason to freeze anybody, unless the records alone show a suspect, as they do
        for a fake shop that many strangers paid.
        """
        unclear = all(
            claim.intent == Intent.COMMERCIAL_DISPUTE and claim.confidence < CONFIDENT_READING
            for _, claim in file.claims()
        )
        answered = any(e.info == CallerInfo.HOW_IT_HAPPENED for e in file.evidence)
        proven = any(seen.band == Band.HIGH for seen in picture.assessments.values())
        return unclear and not answered and not proven

    async def _wait_for_the_story(self, file: CaseFile) -> bool:
        """Ask how it happened. True while an answer, or a better reading, can still come."""
        await ask(
            file, CallerInfo.HOW_IT_HAPPENED, "This may be a quarrel over goods, not a theft."
        )
        hopeful = waiting_for(file, CallerInfo.HOW_IT_HAPPENED) or self._can_read_again(file)
        return hopeful and not self._must_close(file)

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
            if claim.intent == Intent.COMMERCIAL_DISPUTE and claim.confidence < CONFIDENT_READING:
                # Two weak readings that agree are good enough. Otherwise the answer counts.
                agree = answer.intent == claim.intent or answer.story == StoryType.NOT_THEFT
                sure = CONFIDENT_READING if agree else answer.confidence
                claim = replace(claim if agree else answer, confidence=sure)
            elif claim.story == StoryType.UNKNOWN:
                claim = replace(claim, story=answer.story)
        if file.state.quarrel_confirmed:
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
        doubtful = bool(_doubtful(picture)) or self._answer_disagrees(file)
        return has_statement and doubtful and not file.state.story_judged

    async def _judge_story(self, file: CaseFile, picture: Picture) -> None:
        """Let the model compare the caller's story with the records. Done once per case."""
        said = [m.text for m in file.messages]
        said += [e.text for e in file.evidence if e.kind == EvidenceKind.STATEMENT and e.text]
        shown = [r.text for r in picture.check.reasons]
        shown += [r.text for seen in picture.assessments.values() for r in seen.reasons]
        for number, account_id in enumerate(_doubtful(picture), start=1):
            account, history = picture.accounts[account_id], picture.histories[account_id]
            shown += describe_behaviour(f"Account {number}", account, history, file.now)
        opinion = await self.desk.reader.judge_story(
            said, list(dict.fromkeys(shown)), file.context(urgent=True)
        )
        file.state.story_judged = True
        file.state.story_why = opinion.why
        # Two sources must agree before a report counts as a quarrel: the caller's own later
        # words, and the model that compared them with the records. Then the quarrel has its
        # own points, and the opinion is not counted a second time.
        file.state.quarrel_confirmed = (
            opinion.story == StoryType.NOT_THEFT
            and opinion.points <= CLEAR_NO
            and self._answer_disagrees(file)
        )
        file.state.story_points = 0 if file.state.quarrel_confirmed else opinion.points
        file.note(
            "ASSESSMENT",
            "Compared the caller's story with the records",
            detail=opinion.why,
            result="It confirms what the caller said later: a quarrel, not a theft."
            if file.state.quarrel_confirmed
            else f"Worth {opinion.points:+d} points. It can never decide alone.",
            unsure=list(opinion.unsure),
            data={"read_by": opinion.judged_by},
        )

    async def _hear_the_caller(self, file: CaseFile, picture: Picture) -> bool:
        """True while an almost suspicious account deserves one more question.

        The records support the report, yet our signs fall just short. It may be a trick we
        have no sign for, so we ask how it happened and let the model look before we refuse.
        """
        answered = any(e.info == CallerInfo.HOW_IT_HAPPENED for e in file.evidence)
        if answered or not _doubtful(picture) or self._must_close(file):
            return False
        return await ask_for_statement(file, "The records leave it open whether this is a theft.")

    async def _reject(self, file: CaseFile, picture: Picture, also: str = "") -> None:
        """The records speak against a theft: undo any freeze, then close.

        A request that is still on its way can become a freeze after we have closed, and a
        closed case can't lift it. So we wait for the bank's answer first.
        """
        on_its_way = bool(file.live("REQUEST_FREEZE") or file.live("ESCALATE"))
        if on_its_way and not self._must_close(file):
            return
        if file.holding():
            await self.freezer.lift_mistakes(file, picture)
            if file.live("RELEASE_FREEZE") and not self._must_close(file):
                return
        owner = picture.disputed[0].from_account in file.messages[0].customer_accounts
        reasons = [r.text for r in picture.check.reasons if r.points < 0]
        reasons += [r.text for s in picture.assessments.values() for r in s.reasons if r.points < 0]
        because = " ".join(dict.fromkeys(f"{r.rstrip('.')}." for r in [*reasons, also] if r))
        money, doubts = closing.what_became_of_freezes(file, on_its_way)
        await closing.close(
            self.desk,
            file,
            Outcome.REJECTED,
            to_caller_text=to_caller(
                "NOT_THEFT" if owner else "ON_BEHALF", closing.caller_language(file)
            ),
            report=f"Not treated as a theft. {because} {money}",
            why="A wrong freeze harms an innocent person, and the records speak against a theft.",
            unsure=[*file.case.unsure, *doubts],
        )

    # --- 3. Close --------------------------------------------------------------------

    def _must_close(self, file: CaseFile) -> bool:
        """True in the last three city minutes, when the case can't wait any longer."""
        if file.run.ends_at is None:
            return False
        on_its_way = any(file.live(kind) for kind in BANK_DECISIONS)
        margin = LAST_MOMENT if on_its_way else CLOSE_BEFORE_END
        return file.now >= file.run.ends_at - margin

    async def _close_when_done(self, file: CaseFile, picture: Picture) -> None:
        """Close when nothing is left to do, or when the night ends, with an honest outcome."""
        permanent = closing.secured(file, picture, "PERMANENT")
        temporary = closing.secured(file, picture, "TEMPORARY")
        waiting = any(
            file.live(kind)
            for kind in ("REQUEST_FREEZE", "CONFIRM_FREEZE", "RELEASE_FREEZE", "ESCALATE")
        )
        still_open = self.freezer.still_open(file, picture)
        settled = not waiting and not still_open and temporary == 0
        if not settled:
            file.state.settled_at = None
        elif file.state.settled_at is None:
            file.state.settled_at = file.now.isoformat()
            if permanent:
                await self._reassure_caller(file, picture, permanent)
        done = settled and permanent == 0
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
            to_caller_text=closing.theft_caller_text(file, picture, outcome),
            report=closing.theft_report(file, picture, outcome),
            why=self._why_closed(picture, permanent, done),
            frozen=permanent + temporary,
        )

    async def _reassure_caller(self, file: CaseFile, picture: Picture, frozen: int) -> None:
        """Tell the owner at once that the money is safe. The case itself stays open.

        Others who wrote got their answer when they wrote, without any details.
        """
        owner_account = picture.disputed[0].from_account
        for message, claim in file.claims():
            if message.reply or owner_account not in message.customer_accounts:
                continue
            text = to_caller("SAFE_FOR_NOW", claim.language, stolen=picture.stolen, frozen=frozen)
            await self.desk.city.reply(file.run.city_run_id, message.city_message_id, text)
            message.reply = text
            file.note(
                "ACTION",
                "Told the caller that the money is frozen",
                reason="Nobody should wait for good news. The case stays open until the night "
                "ends, because a bank can still change its rule and ask for a new confirmation.",
                bank=message.bank,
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


def _doubtful(picture: Picture) -> list[str]:
    """Accounts that we are not sure about: the middle band, and those just below it."""
    return [
        account_id
        for account_id, seen in picture.assessments.items()
        if seen.band == Band.MIDDLE
        or (MIDDLE_FROM - ALMOST <= seen.score < MIDDLE_FROM and not is_protected(seen))
    ]
