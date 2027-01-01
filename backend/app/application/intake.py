"""A customer wrote. Understand the message and decide where it belongs."""

import asyncio
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import closing
from app.application.case_desk import CaseDesk, CaseFile
from app.application.codec import claim_from_json, claim_to_json
from app.application.identity_case import own_account_facts
from app.application.ports import CallContext
from app.application.record import link_cases
from app.application.results import read_attachment
from app.application.wording import taka, to_caller
from app.domain.grouping import OpenCase, Placement, PlacementKind, place_release, place_report
from app.domain.models import (
    Bank,
    Caller,
    CallerInfo,
    Claim,
    Freeze,
    FreezeStatus,
    Intent,
    Outcome,
)
from app.domain.report_check import find_disputed_transfer
from app.infrastructure.db.tables import (
    Case,
    CaseAccount,
    FreezeRecord,
    LlmCall,
    Message,
    Run,
)

TITLES = {
    "THEFT": "Reported stolen money",
    "RELEASE": "Asks for frozen money back",
    "OTHER": "Asks about somebody else's account",
}


class Intake:
    """Turns an incoming message into a reply, a new case, or an addition to a case."""

    def __init__(self, desk: CaseDesk) -> None:
        self.desk = desk

    async def receive(self, run: Run, event: dict[str, Any]) -> uuid.UUID | None:
        """Store, read and place a message. Returns the case to look at, if there is one."""
        message = await self._store(run, event)
        if message.case_id or message.reply:
            return message.case_id  # a repeat: the work was done before
        caller = Caller(
            message.customer_id,
            message.customer_name,
            Bank(message.bank),
            tuple(message.customer_accounts),
        )
        claim = await self._read(run, message, caller)
        match await self._route(run, message, caller, claim):
            case "THEFT":
                return await self._theft(run, message, caller, claim)
            case "RELEASE":
                return await self._release(run, message, caller, claim)
            case "OTHER":
                return await self._identity(run, message, caller, claim)
        await self._reply(run, message, caller, claim)
        return None

    # --- Reading -----------------------------------------------------------------------

    async def _store(self, run: Run, event: dict[str, Any]) -> Message:
        """Save the message. A repeated event finds the one that is already there."""
        async with self.desk.db.transaction() as session:
            known = await session.scalar(
                select(Message).where(
                    Message.run_id == run.id, Message.city_message_id == event["id"]
                )
            )
            if known:
                return known
            message = Message(
                run_id=run.id,
                city_message_id=event["id"],
                bank=event["bank"],
                customer_id=event["customer"]["id"],
                customer_name=event["customer"]["name"],
                customer_accounts=event["customer"]["accounts"],
                text=event["text"],
                transfer_ref=event.get("transfer_ref"),
                attachments=event.get("attachments", []),
                at=self.desk.city_now(run),
            )
            session.add(message)
            await session.flush()
            return message

    async def _read(self, run: Run, message: Message, caller: Caller) -> Claim:
        """Understand the message with the model, and fetch bank records at the same time."""
        if message.claim:
            return claim_from_json(message.claim)
        records = self.desk.records(run)
        # Fetch the bank records while the model reads. Every city minute counts.
        reading = self.desk.reader.read_message(
            message.text,
            caller,
            message.transfer_ref,
            CallContext(run_id=run.id, message_id=message.id, urgent=bool(message.transfer_ref)),
        )
        prefetch = [records.history(a) for a in caller.accounts]
        if message.transfer_ref:
            prefetch.append(records.transfer(message.transfer_ref))
        claim, *fetched = await asyncio.gather(reading, *prefetch, return_exceptions=True)
        if isinstance(claim, BaseException):
            raise claim
        async with self.desk.db.transaction() as session:
            row = await session.get_one(Message, message.id)
            row.claim = claim_to_json(claim)
        message.claim = claim_to_json(claim)
        return claim

    async def _route(self, run: Run, message: Message, caller: Caller, claim: Claim) -> str:
        """Decide the kind of work: theft, release, identity check, or only a reply."""
        foreign = [a for a in claim.account_ids if a not in caller.accounts]
        names_payment = bool(message.transfer_ref or claim.transfer_refs)
        match claim.intent:
            case Intent.THEFT_REPORT | Intent.COMMERCIAL_DISPUTE:
                return "THEFT"
            case Intent.RELEASE_REQUEST:
                return "RELEASE"
            case Intent.ACCOUNT_INFO_REQUEST if foreign:
                return "OTHER"
            case Intent.UNCLEAR if names_payment or message.attachments:
                return "THEFT"
        return "REPLY"

    # --- Theft ---------------------------------------------------------------------------

    async def _theft(self, run: Run, message: Message, caller: Caller, claim: Claim) -> uuid.UUID:
        """Find the case a theft report belongs to, or open a new one and link related cases."""
        async with self.desk.run_lock(run):
            ref = await self._likely_payment(run, message, claim)
            transfer = await self.desk.records(run).transfer(ref) if ref else None
            suspect = transfer.to_account if transfer else None
            cases = await self._cases(run)
            placement = self._same_story(claim, caller, transfer, cases)
            if placement is None:
                placement = place_report(
                    transfer.ref if transfer else None,
                    suspect,
                    caller.customer_id,
                    [c for c, _ in cases],
                )
            if placement.kind == PlacementKind.SAME and placement.case_key:
                return await self._join(run, message, claim, placement)
            case_id = await self._open(run, message, claim, "THEFT")
            async with self.desk.open(run, case_id) as file:
                if transfer:
                    file.case.victim_account = transfer.from_account
                if placement.duplicate_of:
                    await self._close_duplicate(file, claim, placement)
                else:
                    links = tuple((uuid.UUID(k), a) for k, a in placement.linked_to)
                    await link_cases(file, links)
                for attachment in message.attachments:
                    await read_attachment(self.desk, file, attachment, CallerInfo.PAYMENT_PROOF)
            return case_id

    async def _likely_payment(self, run: Run, message: Message, claim: Claim) -> str | None:
        """A quick guess for grouping. The workflow checks it properly later."""
        if message.transfer_ref:
            return message.transfer_ref
        if claim.transfer_refs:
            return claim.transfer_refs[0]
        if claim.on_behalf_of_other:
            return None
        records = self.desk.records(run)
        histories = {a: await records.history(a) for a in message.customer_accounts}
        return find_disputed_transfer(claim, None, histories).ref

    @staticmethod
    def _same_story(
        claim: Claim, caller: Caller, transfer: Any, cases: list[tuple[OpenCase, Case]]
    ) -> Placement | None:
        """A relative names the victim and the amount instead of a transaction id.

        It works both ways round: the relative may write before or after the victim.
        """
        said = {p.casefold() for p in claim.people}
        for known, row in cases:
            told = {p.casefold() for p in row.state.get("people", [])}
            amounts = set(row.state.get("amounts", []))
            names = {n.casefold() for n in row.state.get("callers", [])}
            stolen = {row.stolen_amount, *amounts} - {0}
            fits_amount = bool(stolen & set(claim.amounts)) or (
                transfer is not None and transfer.amount in amounts
            )
            if fits_amount and (said & names or caller.name.casefold() in told):
                if known.closed:
                    return Placement(
                        PlacementKind.NEW,
                        None,
                        duplicate_of=known.key,
                        why="Same victim and amount",
                    )
                return Placement(
                    PlacementKind.SAME, known.key, why="Names the same victim and the same amount"
                )
        return None

    async def _cases(self, run: Run) -> list[tuple[OpenCase, Case]]:
        """Every case of this run, in the form the grouping rules need."""
        async with self.desk.db.transaction() as session:
            rows = list(await session.scalars(select(Case).where(Case.run_id == run.id)))
            suspects = await _pairs(
                session,
                run,
                CaseAccount.case_id,
                CaseAccount.account_id,
                CaseAccount.role == "SUSPECT",
            )
            frozen = await _pairs(session, run, FreezeRecord.case_id, FreezeRecord.account_id)
            writers = await _pairs(session, run, Message.case_id, Message.customer_id)
        return [
            (
                OpenCase(
                    key=str(c.id),
                    closed=c.status == "CLOSED",
                    kind=c.kind,
                    disputed_transfer=c.disputed_transfer,
                    victim_account=c.victim_account,
                    suspect_accounts=frozenset(suspects.get(c.id, ())),
                    related_transfers=frozenset(c.state.get("disputed", [])),
                    frozen_accounts=frozenset(
                        {*frozen.get(c.id, ()), c.state.get("account_id") or ""} - {""}
                    ),
                    customer_ids=frozenset(writers.get(c.id, ())),
                ),
                c,
            )
            for c in rows
        ]

    async def _join(
        self, run: Run, message: Message, claim: Claim, placement: Placement
    ) -> uuid.UUID:
        """Add the message to an existing case about the same matter."""
        case_id = uuid.UUID(placement.case_key)
        async with self.desk.open(run, case_id) as file:
            await self.desk.city.add_message(
                run.city_run_id, file.case.city_case_id, message.city_message_id
            )
            row = await file.session.get_one(Message, message.id)
            row.case_id = case_id
            file.messages.append(row)
            await _charge_reading_to(file)
            await file.concerns(message.bank, "CALLER")
            _remember_story(file, message, claim)
            file.note(
                "MESSAGE",
                "Another person wrote about the same matter",
                detail=claim.summary,
                reason=placement.why or "It is about the same payment.",
                bank=message.bank,
                data={"language": claim.language, "read_by": claim.read_by},
            )
            if claim.on_behalf_of_other:
                # Tell the relative at once. The rest is for the owner only.
                text = to_caller("ON_BEHALF", claim.language)
                await self.desk.city.reply(run.city_run_id, message.city_message_id, text)
                row.reply = text
        return case_id

    async def _close_duplicate(self, file: CaseFile, claim: Claim, placement: Placement) -> None:
        """The matter was finished earlier: close this case at once and say so kindly."""
        mine = file.messages[0]
        other = claim.on_behalf_of_other or file.case.victim_account not in mine.customer_accounts
        await closing.close(
            self.desk,
            file,
            Outcome.DUPLICATE,
            to_caller_text=to_caller("ON_BEHALF" if other else "ALREADY_HANDLED", claim.language),
            report="The same theft was already handled in an earlier case of tonight.",
            why=placement.why or "The same payment was reported and dealt with before.",
        )

    # --- Release and identity ---------------------------------------------------------------

    async def _release(
        self, run: Run, message: Message, caller: Caller, claim: Claim
    ) -> uuid.UUID | None:
        """Open a release case for the caller's own frozen money, or explain there is none."""
        foreign = [a for a in claim.account_ids if a not in caller.accounts]
        if foreign:
            return await self._identity(run, message, caller, claim)
        freeze = await self._frozen(run, caller, claim)
        if freeze is None:
            text = to_caller("NO_FREEZE", claim.language)
            await self._send(run, message, text)
            return None
        async with self.desk.run_lock(run):
            cases = [c for c, _ in await self._cases(run)]
            placement = place_release(freeze.account_id, caller.customer_id, cases)
            if placement.kind == PlacementKind.SAME and placement.case_key:
                return await self._join(run, message, claim, placement)
            case_id = await self._open(run, message, claim, "RELEASE")
            async with self.desk.open(run, case_id) as file:
                file.state.account_id, file.state.freeze_id = freeze.account_id, freeze.freeze_id
                file.case.frozen_amount = freeze.amount
                file.case.title = f"Asks for {taka(freeze.amount)} of frozen money back"
                account = await file.records.account(freeze.account_id)
                await file.concerns(account.bank, "ACCOUNT")
                for attachment in message.attachments:
                    await read_attachment(self.desk, file, attachment, CallerInfo.SOURCE_OF_MONEY)
            return case_id

    async def _frozen(self, run: Run, caller: Caller, claim: Claim) -> Freeze | None:
        """The freeze the caller means: one of theirs, best matching the amount they named."""
        holding = (FreezeStatus.ACTIVE, FreezeStatus.STARTING, FreezeStatus.UNDER_REVIEW)
        found: list[Freeze] = []
        for account_id in caller.accounts:
            account = await self.desk.records(run).account(account_id, fresh=True)
            found += [f for f in account.freezes if f.status in holding] if account else []
        return min(found, key=lambda f: f.amount not in claim.amounts, default=None)

    async def _identity(
        self, run: Run, message: Message, caller: Caller, claim: Claim
    ) -> uuid.UUID:
        """Open a case for a question about an account that isn't the caller's."""
        account_id = next(a for a in claim.account_ids if a not in caller.accounts)
        case_id = await self._open(run, message, claim, "OTHER")
        async with self.desk.open(run, case_id) as file:
            file.state.account_id = account_id
        return case_id

    async def _open(self, run: Run, message: Message, claim: Claim, kind: str) -> uuid.UUID:
        """Open the case in the city, then in our records. Safe to repeat after a crash."""
        city_case_id = await self.desk.city.open_case(run.city_run_id, [message.city_message_id])
        async with self.desk.db.transaction() as session:
            case = await session.scalar(
                select(Case).where(Case.run_id == run.id, Case.city_case_id == city_case_id)
            )
            if case is None:
                case = Case(
                    run_id=run.id,
                    city_case_id=city_case_id,
                    kind=kind,
                    title=TITLES[kind],
                    summary=claim.summary,
                    urgent=kind == "THEFT",
                    opened_at=self.desk.city_now(run),
                    state={},
                )
                session.add(case)
                await session.flush()
            row = await session.get_one(Message, message.id)
            row.case_id = case.id
            case_id = case.id
        async with self.desk.open(run, case_id) as file:
            await _charge_reading_to(file)
            await file.concerns(message.bank, "CALLER")
            _remember_story(file, message, claim)
            file.note(
                "MESSAGE",
                f"{TITLES[kind]}, in {claim.language.value.capitalize()}",
                detail=claim.summary,
                bank=message.bank,
                status="UNSURE" if claim.confidence < 0.6 else "OK",
                unsure=["Whether we understood the message right"]
                if claim.confidence < 0.6
                else [],
                evidence=[message.transfer_ref] if message.transfer_ref else [],
                data={
                    "language": claim.language,
                    "read_by": claim.read_by,
                    "warnings": list(claim.warnings),
                },
            )
        return case_id

    # --- Messages that need no case ------------------------------------------------------------

    async def _reply(self, run: Run, message: Message, caller: Caller, claim: Claim) -> None:
        """Answer a message that needs no case, from bank documents, notices and own accounts."""
        if claim.intent in (Intent.SPAM, Intent.THANKS, Intent.UNCLEAR):
            await self._send(run, message, to_caller(claim.intent.value, claim.language))
            return
        context = CallContext(run_id=run.id, message_id=message.id)
        question = " ".join([message.text, *claim.search_terms])
        now = self.desk.city_now(run)
        passages = await self.desk.library.passages(run.id, caller.bank, question, now)
        facts = await own_account_facts(self.desk.records(run), list(caller.accounts))
        answer = await self.desk.reader.answer_question(
            message.text, claim.language, caller.bank, now, passages, facts, context
        )
        await self._send(run, message, answer.text, list(answer.sources))

    async def _send(
        self, run: Run, message: Message, text: str, sources: list[str] | None = None
    ) -> None:
        """Send the reply and remember it, with the documents it was based on."""
        await self.desk.city.reply(run.city_run_id, message.city_message_id, text)
        async with self.desk.db.transaction() as session:
            row = await session.get_one(Message, message.id)
            row.reply, row.reply_sources = text, sources or []


def _remember_story(file: CaseFile, message: Message, claim: Claim) -> None:
    """Keep the names and amounts that let a later message join this case."""
    file.state.people += [p for p in claim.people if p not in file.state.people]
    file.state.amounts += [a for a in claim.amounts if a not in file.state.amounts]
    if message.customer_name not in file.state.callers:
        file.state.callers.append(message.customer_name)


async def _charge_reading_to(file: CaseFile) -> None:
    """The cost of reading a message belongs to the case the message ended up in."""
    for message in file.messages:
        for call in await file.session.scalars(
            select(LlmCall).where(LlmCall.message_id == message.id, LlmCall.case_id.is_(None))
        ):
            call.case_id = file.case.id


async def _pairs(
    session: AsyncSession, run: Run, key: Any, value: Any, *where: Any
) -> dict[uuid.UUID, set[str]]:
    """Group values by case, such as the suspect accounts of every case."""
    rows = await session.execute(select(key, value).where(key.class_.run_id == run.id, *where))
    grouped: dict[uuid.UUID, set[str]] = {}
    for case_id, item in rows:
        if case_id is not None:
            grouped.setdefault(case_id, set()).add(item)
    return grouped
