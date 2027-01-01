"""The release workflow: somebody wants frozen money back.

City Notice 2 asks for a full check before a release, and every bank wants the owner's
explanation to fit its records. Owning the account is necessary, never sufficient.
"""

from dataclasses import replace
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from app.application import closing
from app.application.asking import ask, waiting_for
from app.application.case_desk import CaseDesk, CaseFile
from app.application.codec import claim_from_json
from app.application.results import digest, read_new_files
from app.application.wording import taka, to_caller
from app.domain.models import (
    Account,
    AccountTransfer,
    Assessment,
    Band,
    CallerInfo,
    Claim,
    EvidenceKind,
    Freeze,
    FreezeStatus,
    Outcome,
    Reason,
    Transfer,
)
from app.domain.release import (
    REASON_PAPERS,
    ReleaseAssessment,
    ReleaseVerdict,
    assess_release,
    could_be_proven,
    find_frozen_payment,
)
from app.domain.rulebook import plan_release, resolve_rulebook
from app.infrastructure.db.tables import Case, CaseAccount, FreezeRecord

LOOK_AGAIN = timedelta(minutes=2)
CLOSE_BEFORE_END = timedelta(minutes=3)
NO_REASON_PAPER = (
    "The caller sent a paper that shows that money arrived, not why. An invoice, a contract or a "
    "payslip would."
)


class ReleaseCase:
    """Decides whether frozen money goes back to its owner."""

    def __init__(self, desk: CaseDesk) -> None:
        self.desk = desk

    async def look(self, file: CaseFile) -> None:
        """Work out what the release still needs, then lift the freeze or refuse."""
        if file.closed:
            return
        await digest(self.desk, file)
        await read_new_files(self.desk, file)
        file.state.next_check_at = (file.now + LOOK_AGAIN).isoformat()
        account = await file.records.account(file.state.account_id, fresh=True)
        freeze = self._freeze(account, file.state.freeze_id)
        if file.state.freeze_id in file.state.freezes_lifted:
            await self._released(file, account)
            return
        if freeze is None:
            await self._already_gone(file)
            return

        history = await file.records.history(account.account_id, fresh=True)
        payment = find_frozen_payment(freeze, history)
        if payment:
            await file.add_evidence(payment.ref, EvidenceKind.TRACE, account_id=account.account_id)
        await file.add_evidence(
            account.account_id, EvidenceKind.ACCOUNT_CHECK, account_id=account.account_id
        )
        statement = self._statement(file)
        if statement is None:
            await ask(
                file,
                CallerInfo.SOURCE_OF_MONEY,
                "A release needs to know where the money came from.",
            )
            if waiting_for(file, CallerInfo.SOURCE_OF_MONEY) and not self._must_close(file):
                return

        theft, reported = await self._our_own_theft_case(file, freeze)
        seen = assess_release(
            account,
            history,
            freeze,
            payment,
            statement or file.claims()[0][1],
            theft,
            reported,
            self._paper_fits(file, payment),
            own_words=" ".join(
                [m.text for m in file.messages]
                + [e.text for e in file.evidence if e.kind == EvidenceKind.STATEMENT and e.text]
            ),
        )
        if any(facts["kind"] not in REASON_PAPERS for facts in _papers(file)):
            seen = replace(seen, unsure=(*seen.unsure, NO_REASON_PAPER))
        self._record(file, account, freeze, seen)
        if could_be_proven(seen) and not self._must_close(file):
            why = "A first payment can be honest. An invoice or a contract could show it."
            await ask(file, CallerInfo.PAYMENT_PROOF, why)
            if waiting_for(file, CallerInfo.PAYMENT_PROOF):
                return
        if seen.verdict == ReleaseVerdict.RELEASE:
            await self._lift(file, account, freeze, seen)
        elif (
            seen.verdict == ReleaseVerdict.REFUSE
            or self._must_close(file)
            or not waiting_for(file, CallerInfo.SOURCE_OF_MONEY)
        ):
            await self._refuse(file, freeze, seen)

    # --- Facts ------------------------------------------------------------------------

    @staticmethod
    def _freeze(account: Account | None, freeze_id: str | None) -> Freeze | None:
        """The freeze in question, if it still holds money."""
        holding = (FreezeStatus.ACTIVE, FreezeStatus.STARTING, FreezeStatus.UNDER_REVIEW)
        for freeze in account.freezes if account else ():
            if freeze.freeze_id == freeze_id and freeze.status in holding:
                return freeze
        return None

    @staticmethod
    def _statement(file: CaseFile) -> Claim | None:
        """What the owner told us about where the money came from, if they answered."""
        for row in file.evidence:
            if row.info == CallerInfo.SOURCE_OF_MONEY and row.facts.get("claim"):
                return claim_from_json(row.facts["claim"])
        return None

    @staticmethod
    def _paper_fits(file: CaseFile, payment: AccountTransfer | None) -> bool | None:
        """Does a paper from the caller agree with the bank's record? None without a paper."""
        papers = [
            facts
            for facts in _papers(file)
            if facts["kind"] in REASON_PAPERS and facts["amounts"] and not facts.get("altered")
        ]
        if payment is None or not papers:
            return None
        return any(
            payment.amount in paper["amounts"]
            and (not paper["refs"] or payment.ref in paper["refs"])
            for paper in papers
        )

    async def _our_own_theft_case(
        self, file: CaseFile, freeze: Freeze
    ) -> tuple[Assessment | None, Transfer | None]:
        """If we placed this freeze tonight, weigh what we knew when we did."""
        row = (
            await file.session.execute(
                select(CaseAccount, Case)
                .join(FreezeRecord, FreezeRecord.case_id == CaseAccount.case_id)
                .join(Case, Case.id == CaseAccount.case_id)
                .where(
                    FreezeRecord.run_id == file.run.id,
                    FreezeRecord.freeze_id == freeze.freeze_id,
                    CaseAccount.account_id == freeze.account_id,
                )
            )
        ).first()
        if row is None:
            return None, None
        known, case = row
        reasons = tuple(
            Reason(r["code"], r["points"], r["text"], tuple(r["evidence"])) for r in known.reasons
        )
        seen = Assessment(known.score or 0, Band(known.band or Band.MIDDLE), reasons)
        reported = await file.records.transfer(case.disputed_transfer)
        return seen, reported

    def _must_close(self, file: CaseFile) -> bool:
        """True in the last three city minutes, when a decision can't wait any longer."""
        return bool(file.run.ends_at and file.now >= file.run.ends_at - CLOSE_BEFORE_END)

    # --- Decisions ----------------------------------------------------------------------

    def _record(
        self, file: CaseFile, account: Account, freeze: Freeze, seen: ReleaseAssessment
    ) -> None:
        """Note our judgement and its reasons, when it changed."""
        file.case.score, file.case.unsure = seen.score, list(seen.unsure)
        file.case.frozen_amount = freeze.amount
        if not file.state.is_news("release", f"{seen.verdict}:{seen.score}"):
            return
        file.note(
            "ASSESSMENT",
            {
                ReleaseVerdict.RELEASE: "The records support the owner: the freeze was a mistake",
                ReleaseVerdict.REFUSE: "The owner's story does not fit the records",
                ReleaseVerdict.ASK_SOURCE: "Not enough to decide yet",
            }[seen.verdict],
            detail=" ".join(f"{r.text.rstrip('.')} ({r.points:+d})." for r in seen.reasons),
            reason="Owning the account is not a reason to lift a freeze. The story must be true.",
            bank=account.bank,
            evidence=[e for e in (seen.frozen_payment, account.account_id) if e],
            unsure=list(seen.unsure),
            data={"score": seen.score},
        )

    async def _lift(
        self, file: CaseFile, account: Account, freeze: Freeze, seen: ReleaseAssessment
    ) -> None:
        """Ask the bank to lift the freeze, with the evidence its rule wants."""
        tries = file.actions_of("RELEASE_FREEZE", freeze_id=freeze.freeze_id)
        if any(a.status in ("QUEUED", "STARTED", "UNKNOWN") for a in tries):
            return
        if len(tries) >= 3:
            await self._refuse(file, freeze, seen)
            return
        policies = await self.desk.library.policies(file.run.id)
        rulebook = resolve_rulebook(account.bank, policies, file.now)
        plan = plan_release(rulebook, account.account_id, file.evidence_items())
        if not plan.ready:
            for info in plan.ask:
                await ask(file, info, plan.explanation)
            if any(waiting_for(file, info) for info in plan.ask) and not self._must_close(file):
                return
        why = " ".join(r.text for r in seen.reasons if r.points > 0) or "The records fit."
        await file.act(
            "RELEASE_FREEZE",
            {"freeze_id": freeze.freeze_id, "reason": why, "evidence": list(plan.evidence)},
            key=f"release:{freeze.freeze_id}:{len(tries)}",
            title=f"Asked {account.bank} to lift the freeze on {taka(freeze.amount)}",
            reason=plan.explanation or why,
            bank=account.bank,
            documents=[rulebook.release.basis] if rulebook.release else [],
            evidence=list(plan.evidence),
        )

    async def _released(self, file: CaseFile, account: Account | None) -> None:
        """The bank lifted the freeze: close the case and tell the owner."""
        amount = file.case.frozen_amount
        # Our own theft case must know, or it would freeze the same money again.
        ours = await file.session.get(FreezeRecord, (file.run.id, file.state.freeze_id))
        if ours:
            ours.status = "RELEASED"
        await closing.close(
            self.desk,
            file,
            Outcome.RELEASED,
            to_caller_text=to_caller("RELEASED", closing.caller_language(file), frozen=amount),
            report=f"Freeze {file.state.freeze_id} on {taka(amount)} in "
            f"{file.state.account_id} was lifted. The frozen payment fits the account's own "
            "history and the owner's explanation.",
            why="A wrong freeze should end as soon as the records show it was wrong.",
        )

    async def _refuse(self, file: CaseFile, freeze: Freeze, seen: ReleaseAssessment) -> None:
        """The freeze stays: close the case and say what would help."""
        against = " ".join(f"{r.text.rstrip('.')}." for r in seen.reasons if r.points < 0)
        await closing.close(
            self.desk,
            file,
            Outcome.RELEASE_REFUSED,
            to_caller_text=to_caller(
                "RELEASE_REFUSED", closing.caller_language(file), frozen=freeze.amount
            ),
            report=f"Freeze {freeze.freeze_id} on {taka(freeze.amount)} in {freeze.account_id} "
            f"stays. {against}",
            why="The explanation and the records disagree, so the freeze stays.",
            frozen=freeze.amount,
        )

    async def _already_gone(self, file: CaseFile) -> None:
        """The freeze had ended before we could judge it."""
        await closing.close(
            self.desk,
            file,
            Outcome.RELEASED,
            to_caller_text=to_caller("NO_FREEZE", closing.caller_language(file)),
            report=f"Freeze {file.state.freeze_id} no longer holds money, so nothing was lifted.",
            why="The freeze had already ended when we looked.",
        )


def _papers(file: CaseFile) -> list[dict[str, Any]]:
    """What we read from the caller's files, as far as they could be read."""
    return [
        e.facts for e in file.evidence if e.kind == EvidenceKind.FILE and e.facts.get("readable")
    ]
