"""Somebody asks about an account that isn't theirs.

City Notice 2: seeing a record is not permission to tell a customer about it. Others get
details only after a full check: the one-time code sent to the account's phone, and a
correct description of its recent activity. A recent SIM change makes the code worthless.
"""

from app.application import closing
from app.application.asking import ask, waiting_for
from app.application.case_desk import HOLDING, CaseDesk, CaseFile
from app.application.codec import claim_from_json
from app.application.results import digest
from app.application.wording import to_caller
from app.domain.access import activity_matches_records, code_is_worthless, may_discuss
from app.domain.models import Caller, CallerInfo, Outcome


class IdentityCase:
    """Runs the identity check before anything is said about somebody else's account."""

    def __init__(self, desk: CaseDesk) -> None:
        self.desk = desk

    async def look(self, file: CaseFile) -> None:
        """Work out what the identity check still needs, then answer or refuse."""
        if file.closed:
            return
        await digest(self.desk, file)
        account = await file.records.account(file.state.account_id)
        message = file.messages[0]
        caller = Caller(
            message.customer_id,
            message.customer_name,
            message.bank,
            tuple(message.customer_accounts),
        )
        if account is None or not account.connected:
            await self._refuse(file, "The account's bank shares no details with us.")
            return
        decision = may_discuss(
            caller,
            account,
            file.now,
            code_matches=self._code(file),
            activity_matches=await self._activity(file),
        )
        if file.state.is_news("access", decision.why):
            file.note(
                "ASSESSMENT",
                "Checked whether the caller may hear about this account",
                reason=decision.why,
                documents=["CN-02"],
                bank=account.bank,
            )
        if decision.allowed:
            await self._answer(file)
            return
        if decision.send_code:
            await file.act(
                "SEND_CODE",
                {"account_id": account.account_id},
                key=f"code:{account.account_id}",
                title="Sent a one-time code to the phone registered on the account",
                reason=decision.why,
                bank=account.bank,
            )
        for info in decision.ask:
            if info == CallerInfo.ONE_TIME_CODE and not self._code_was_sent(file):
                continue
            await ask(file, info, decision.why)
        hopeful = self._waiting(file) or file.live("SEND_CODE")
        if not hopeful or self._must_close(file):
            await self._refuse(file, decision.why)

    @staticmethod
    def _code_was_sent(file: CaseFile) -> bool:
        """Has the account's phone received our one-time code?"""
        return any(a.status == "DONE" for a in file.actions_of("SEND_CODE"))

    @staticmethod
    def _waiting(file: CaseFile) -> bool:
        """Can an answer still come that would change the decision?"""
        return any(
            waiting_for(file, info)
            for info in (CallerInfo.ONE_TIME_CODE, CallerInfo.RECENT_ACTIVITY)
        )

    @staticmethod
    def _must_close(file: CaseFile) -> bool:
        """True in the last three city minutes, when a decision can't wait any longer."""
        return bool(file.run.ends_at and (file.run.ends_at - file.now).total_seconds() <= 180)

    @staticmethod
    def _code(file: CaseFile) -> bool | None:
        """Did the caller give the right code? None while we don't know."""
        answers = [e for e in file.evidence if e.info == CallerInfo.ONE_TIME_CODE]
        if answers:
            return any(e.facts.get("code_matches") for e in answers)
        asked = file.actions_of("ASK_CALLER", info=CallerInfo.ONE_TIME_CODE.value)
        declined = any((a.result or {}).get("status") == "NONE" for a in asked)
        return False if declined else None

    @staticmethod
    async def _activity(file: CaseFile) -> bool | None:
        """Did the caller describe the account's recent activity correctly? None while unknown."""
        for row in file.evidence:
            if row.info == CallerInfo.RECENT_ACTIVITY and row.facts.get("claim"):
                # What the caller knows from their own payments proves nothing.
                own = file.messages[0].customer_accounts
                history = await file.records.history(file.state.account_id)
                unknown = [t for t in history if t.other not in own]
                account = await file.records.account(file.state.account_id)
                at_least = 2 if account and code_is_worthless(account, file.now) else 1
                claim = claim_from_json(row.facts["claim"])
                return activity_matches_records(claim, unknown, at_least)
        asked = file.actions_of("ASK_CALLER", info=CallerInfo.RECENT_ACTIVITY.value)
        declined = any((a.result or {}).get("status") == "NONE" for a in asked)
        return False if declined else None

    async def _answer(self, file: CaseFile) -> None:
        """The caller passed the full check: answer the question about the account."""
        facts = await own_account_facts(file.records, [file.state.account_id])
        language = closing.caller_language(file)
        answer = await self.desk.reader.answer_question(
            file.messages[0].text,
            language,
            file.messages[0].bank,
            file.now,
            [],
            facts,
            file.context(),
        )
        await closing.close(
            self.desk,
            file,
            Outcome.REJECTED,
            to_caller_text=answer.text,
            report="The caller passed the full identity check of City Notice 2 and was told "
            "what they asked about the account. No freeze was needed.",
            why="Code and recent activity were both right.",
        )

    async def _refuse(self, file: CaseFile, why: str) -> None:
        """Close without sharing anything, and say how the owner can get help."""
        await closing.close(
            self.desk,
            file,
            Outcome.REJECTED,
            to_caller_text=to_caller("PRIVATE", closing.caller_language(file)),
            report=f"Nothing about {file.state.account_id} was shared. {why}",
            why="Being able to see a record is not permission to tell a customer about it.",
        )


async def own_account_facts(records, account_ids: list[str]) -> list[str]:
    """Short sentences about accounts the caller may hear about."""
    facts: list[str] = []
    for account_id in account_ids:
        account = await records.account(account_id, fresh=True)
        if account is None or not account.connected:
            continue
        facts.append(f"Account {account_id}: balance {account.balance:,} Tk.")
        for freeze in (f for f in account.freezes if f.status in HOLDING):
            facts.append(f"Account {account_id}: {freeze.amount:,} Tk is frozen.")
        for t in (await records.history(account_id, fresh=True))[:5]:
            way = "received" if t.direction == "IN" else "sent"
            facts.append(f"Account {account_id}: {way} {t.amount:,} Tk on {t.at:%d %b at %H:%M}.")
    return facts
