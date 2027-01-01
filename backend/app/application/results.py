"""Take in what came back: bank decisions, callers' answers and their files.

Every look at a case starts here. A result is digested once, however often it is seen,
because its action id is remembered in the case state.
"""

import re
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from app.application.case_desk import CaseDesk, CaseFile
from app.application.codec import claim_to_json
from app.application.wording import ASK_WORDS, taka
from app.domain.models import Caller, CallerInfo, EvidenceKind, RejectionReason
from app.domain.rulebook import after_rejection
from app.infrastructure.db.tables import FreezeRecord, OutboxAction

# Answers whose meaning matters. The others only need the ids or the code in them.
WORTH_READING = (
    CallerInfo.HOW_IT_HAPPENED,
    CallerInfo.SOURCE_OF_MONEY,
    CallerInfo.RECENT_ACTIVITY,
    CallerInfo.AMOUNT_AND_TIME,
    CallerInfo.RECIPIENT,
)
TRANSFER_REF = re.compile(r"\bTX-\d+\b", re.IGNORECASE)

ACTION_WORDS = {
    "WATCH_ACCOUNT": "watch the account",
    "ASK_CALLER": "ask the caller",
    "REQUEST_FREEZE": "send the freeze request",
    "CONFIRM_FREEZE": "send the confirmation",
    "RELEASE_FREEZE": "send the release request",
    "ESCALATE": "ask for an approval",
    "SEND_CODE": "send a one-time code",
    "LIST_REQUESTS": "ask the bank which requests it has",
}
REJECTION_WORDS = {
    RejectionReason.BASIS_INVALID: "that document doesn't allow it, or isn't in force",
    RejectionReason.EVIDENCE_MISSING: "the bank's rule needs other evidence",
    RejectionReason.POLICE_REPORT_REQUIRED: "the amount needs a police report",
    RejectionReason.OVER_LIMIT: "the amount is over the bank's limit for one request",
    RejectionReason.WRONG_CHANNEL: "the request used the wrong channel for this time",
    RejectionReason.DUPLICATE_REQUEST: "the bank takes one request per account in a case",
    RejectionReason.INSUFFICIENT_BALANCE: "the account no longer has that much free money",
    RejectionReason.FREEZE_ENDED: "the freeze had already ended",
}


async def digest(desk: CaseDesk, file: CaseFile) -> None:
    """Take in every finished or troubled action that we haven't looked at yet."""
    for action in list(file.actions):
        if action.idempotency_key.startswith("recheck:"):
            continue  # the outbox's own question to a bank; it reports back by itself
        if not file.state.is_news(f"action:{action.id}", action.status):
            continue
        if action.status == "DONE":
            await _take_in(desk, file, action, action.result or {})
        elif action.status == "UNKNOWN":
            file.note(
                "RESULT",
                "The bank did not answer",
                reason="The request may or may not have worked, so we check before sending again.",
                status="UNSURE",
                unsure=[f"Whether {action.type.replace('_', ' ').lower()} reached the bank"],
                data={"action": str(action.id)},
            )
        elif action.status == "FAILED":
            file.note(
                "RESULT",
                f"Could not {ACTION_WORDS[action.type]}",
                result=action.error or "No reason given",
                status="FAILED",
                data={"action": str(action.id)},
            )


BANK_DECISIONS = ("REQUEST_FREEZE", "CONFIRM_FREEZE", "RELEASE_FREEZE")


async def take_in_late_answers(desk: CaseDesk, file: CaseFile) -> None:
    """A bank answered after we had closed the case. The record must still tell the truth."""
    late = [
        a
        for a in file.actions
        if a.type in BANK_DECISIONS
        and a.status == "DONE"
        and file.state.is_news(f"action:{a.id}", a.status)
    ]
    for action in late:
        await _take_in(desk, file, action, action.result or {})
    if late:
        file.case.frozen_amount = stolen_money_held(file)
        doubt = "A bank answered after the case was closed. See the last steps of the record."
        if doubt not in file.case.unsure:
            file.case.unsure = [*file.case.unsure, doubt]


def stolen_money_held(file: CaseFile) -> int:
    """How much stolen money our freezes hold. What left before a freeze came is not held."""
    return sum(
        min(sum(f.amount for f in file.holding(account_id)), file.state.resting.get(account_id, 0))
        for account_id in {f.account_id for f in file.holding()}
    )


async def _take_in(
    desk: CaseDesk, file: CaseFile, action: OutboxAction, result: dict[str, Any]
) -> None:
    """Send each kind of result to the function that understands it."""
    match action.type:
        case "ASK_CALLER":
            info = CallerInfo(action.params["info"])
            if result.get("status") == "AVAILABLE":
                await take_answer(desk, file, info, action.params.get("message_id"), result)
            else:
                later = result.get("status") == "LATER"
                file.note(
                    "RESULT",
                    f"The caller {'will send' if later else 'does not have'} {ASK_WORDS[info]}"
                    + (" later" if later else ""),
                    status="WAITING" if later else "OK",
                )
        case "REQUEST_FREEZE":
            _freeze_answered(desk, file, action, result)
        case "CONFIRM_FREEZE":
            _confirm_answered(file, action, result)
        case "RELEASE_FREEZE":
            _release_answered(file, action, result)
        case "ESCALATE":
            await _approval_answered(file, action, result)
        case "SEND_CODE":
            file.note("RESULT", "A one-time code went to the account's registered phone")
        case "WATCH_ACCOUNT":
            file.note("RESULT", f"Watching {action.params['account_id']} for new transfers")
        case "LIST_REQUESTS":
            _adopt_known_freezes(desk, file, result)


# --- Callers --------------------------------------------------------------------------


async def take_answer(
    desk: CaseDesk,
    file: CaseFile,
    info: CallerInfo,
    message_id: str | None,
    answer: dict[str, Any],
) -> None:
    """Store a caller's answer as evidence and read what it says. It stays a claim."""
    text = answer.get("text", "")
    writer = next((m for m in file.messages if m.city_message_id == message_id), file.messages[0])
    facts: dict[str, Any] = {"message_id": message_id}
    if info in WORTH_READING and text:
        caller = Caller(
            writer.customer_id, writer.customer_name, writer.bank, tuple(writer.customer_accounts)
        )
        claim = await desk.reader.read_message(
            _in_context(writer.text, info, text), caller, None, file.context(urgent=True)
        )
        facts["claim"] = claim_to_json(claim)
    added = await file.add_evidence(
        answer["evidence_id"],
        EvidenceKind.STATEMENT,
        info=info,
        # Codes are secrets and need no keeping once compared; see identity_case.
        text="" if info == CallerInfo.ONE_TIME_CODE else text,
        facts=facts,
    )
    if not added:
        return
    if info == CallerInfo.ONE_TIME_CODE:
        facts["code_matches"] = _code_matches(file, text)
    file.state.file_refs += [
        ref.upper() for ref in TRANSFER_REF.findall(text) if ref.upper() not in file.state.file_refs
    ]
    file.note(
        "RESULT",
        f"The caller told us {ASK_WORDS[info]}"
        if info not in (CallerInfo.POLICE_REPORT, CallerInfo.PAYMENT_PROOF)
        else f"The caller sent {ASK_WORDS[info]}",
        detail=facts.get("claim", {}).get("summary", ""),
        evidence=[answer["evidence_id"]],
        bank=writer.bank,
    )
    for attachment in answer.get("attachments", []):
        await read_attachment(desk, file, attachment, info, message_id)


def _in_context(first_message: str, info: CallerInfo, answer: str) -> str:
    """An answer read alone is easily misunderstood, so the model sees the first message too.

    Recent activity is the exception: it must be judged by the answer only, or the caller
    would get credit for facts that came from somewhere else.
    """
    if info == CallerInfo.RECENT_ACTIVITY:
        return answer
    return f"{first_message}\n\nLater, asked {ASK_WORDS[info]}: {answer}"


def _code_matches(file: CaseFile, text: str) -> bool:
    """Does the caller's answer contain the one-time code we sent?"""
    sent = [(a.result or {}).get("code", "") for a in file.actions_of("SEND_CODE")]
    digits = re.sub(r"\D", "", text)
    return any(code and re.sub(r"\D", "", code) in digits for code in sent)


async def read_attachment(
    desk: CaseDesk,
    file: CaseFile,
    attachment: dict[str, Any],
    info: CallerInfo | None,
    message_id: str | None,
) -> None:
    """Read a caller's PDF and compare it with the bank records."""
    file_id = attachment["id"]
    if any(e.evidence_id == file_id for e in file.evidence):
        return
    pdf = await desk.city.file(file.run.city_run_id, file_id)
    seen = await desk.reader.read_file(pdf, info, file.context(urgent=True))
    # What the paper is counts, not what we asked for: a receipt is no police report.
    is_report = seen.kind == "POLICE_REPORT"
    if info == CallerInfo.POLICE_REPORT and not is_report:
        info = None
    await file.add_evidence(
        file_id,
        EvidenceKind.FILE,
        info=CallerInfo.POLICE_REPORT if is_report else info,
        text=seen.summary,
        facts={
            "message_id": message_id,
            "kind": seen.kind,
            "refs": list(seen.transfer_refs),
            "amounts": list(seen.amounts),
            "readable": seen.readable,
        },
    )
    file.state.file_refs += [r for r in seen.transfer_refs if r not in file.state.file_refs]
    file.state.file_amounts += [a for a in seen.amounts if a not in file.state.file_amounts]
    if not file.state.disputed:
        fits, why = None, "Used to find the payment. We compare it once the payment is known."
    else:
        fits, why = await _fits_records(
            file, seen.readable, seen.transfer_refs, seen.amounts, complete=is_report
        )
    if is_report and fits:
        file.state.report_file_ok.append(file_id)
    file.note(
        "RESULT",
        f"Read the caller's file: {attachment.get('name', file_id)}",
        detail=seen.summary,
        reason=why,
        status="UNSURE" if fits is False else "OK",
        evidence=[file_id],
        unsure=[f"The file {file_id} does not clearly match the records"] if fits is False else [],
    )


async def read_new_files(desk: CaseDesk, file: CaseFile) -> None:
    """Read files that came with a message and haven't been read yet."""
    for message in file.messages:
        for attachment in message.attachments:
            await read_attachment(desk, file, attachment, None, message.city_message_id)


async def accept_matching_reports(file: CaseFile) -> None:
    """Compare police reports that came before we knew which payment is meant."""
    for row in file.evidence:
        is_open = row.info == CallerInfo.POLICE_REPORT and row.kind == EvidenceKind.FILE
        if not is_open or row.evidence_id in file.state.report_file_ok:
            continue
        facts = row.facts
        fits, why = await _fits_records(
            file, facts["readable"], facts["refs"], facts["amounts"], complete=True
        )
        if fits:
            file.state.report_file_ok.append(row.evidence_id)
        if file.state.is_news(f"report:{row.evidence_id}", why):
            file.note(
                "ASSESSMENT",
                "Compared the police report with the bank records",
                reason=why,
                status="OK" if fits else "UNSURE",
                evidence=[row.evidence_id, *file.state.disputed],
            )


async def _fits_records(
    file: CaseFile,
    readable: bool,
    refs: Sequence[str],
    amounts: Sequence[int],
    *,
    complete: bool,
) -> tuple[bool, str]:
    """Does a paper agree with the bank record? A police report must also be `complete`.

    NB-M03 1.3 wants the amount and the transaction on a report to match. So both must be
    there, and they must belong to the same payment, or a report about something else of the
    same size would pass.
    """
    if not readable:
        return False, "The file could not be read, so it proves nothing."
    disputed = file.state.disputed
    found = [t for t in [await file.records.transfer(ref) for ref in disputed] if t]
    stolen = {t.amount for t in found} | {sum(t.amount for t in found)}
    if refs and not set(refs) & set(disputed):
        return False, "The file names a different transaction from the one in this case."
    if amounts and not set(amounts) & stolen:
        return False, "The amount in the file differs from the bank record."
    if not refs and not amounts:
        return False, "The file names neither the transaction nor the amount."
    if complete:
        if not refs or not amounts:
            missing = "amount" if refs else "transaction"
            return False, f"The report doesn't name the {missing}, so it can't prove this payment."
        named = {t.amount for t in found if t.ref in refs} | {sum(t.amount for t in found)}
        if not named & set(amounts):
            return False, "The amount on the report belongs to a different payment of this case."
    return True, "The file agrees with the bank record."


# --- Banks ----------------------------------------------------------------------------


def _rejected(file: CaseFile, action: OutboxAction, result: dict[str, Any], what: str) -> None:
    """Note a bank's refusal in plain words, with what we do next."""
    reason = result.get("reason", "")
    words = REJECTION_WORDS.get(reason, "a reason we do not know")
    file.note(
        "RESULT",
        f"The bank refused {what}",
        reason=f"Its answer: {words} ({reason}).",
        result=f"Next: {after_rejection(reason).value.replace('_', ' ').lower()}.",
        status="FAILED",
        bank=_bank_of(file, action),
        documents=[action.params["basis"]] if action.params.get("basis") else [],
    )


def _bank_of(file: CaseFile, action: OutboxAction) -> str | None:
    """Which bank is this action about?"""
    account_id = action.params.get("account_id")
    freeze_id = action.params.get("freeze_id")
    for freeze in file.freezes:
        if freeze.account_id == account_id or freeze.freeze_id == freeze_id:
            return freeze.bank
    return action.params.get("bank_hint")


def _freeze_answered(
    desk: CaseDesk, file: CaseFile, action: OutboxAction, result: dict[str, Any]
) -> None:
    """The bank answered a freeze request."""
    account_id, amount = action.params["account_id"], action.params["amount"]
    if result.get("status") != "ACCEPTED":
        _rejected(file, action, result, f"to freeze {taka(amount)} in {account_id}")
        return
    store_freeze(
        desk, file, action, result["freeze_id"], result["kind"], result.get("renewed", False)
    )


def store_freeze(
    desk: CaseDesk,
    file: CaseFile,
    action: OutboxAction,
    freeze_id: str,
    kind: str,
    renewed: bool,
) -> None:
    """Record a freeze that the bank accepted, or the longer life of a renewed one."""
    account_id, amount = action.params["account_id"], action.params["amount"]
    basis = action.params["basis"]
    written = int(file.state.noted.get(f"lasts:{basis}", 0))
    lasts = min(written, desk.real_minutes.get((file.run.id, basis), written))
    file.state.noted[f"life:{freeze_id}"] = str(lasts)
    # The bank's own time counts, not the moment we got round to reading the result.
    since = (action.ready_at or file.now).astimezone(file.now.tzinfo)
    expires = since + timedelta(minutes=lasts) if kind == "TEMPORARY" and lasts else None
    freeze = next((f for f in file.freezes if f.freeze_id == freeze_id), None)
    if freeze is None:
        bank = file.state.noted.get(f"bank:{account_id}", "")
        freeze = FreezeRecord(
            run_id=file.run.id,
            freeze_id=freeze_id,
            case_id=file.case.id,
            account_id=account_id,
            bank=bank,
            amount=amount,
            kind=kind,
            status="ACTIVE",
            basis=action.params["basis"],
            expires_at=expires,
            created_at=since,
        )
        file.session.add(freeze)
        file.freezes.append(freeze)
    else:
        freeze.status, freeze.expires_at = "ACTIVE", expires
    until = f" until {expires:%H:%M}" if expires else ""
    file.note(
        "RESULT",
        f"{'Renewed the freeze on' if renewed else 'Froze'} {taka(amount)} in {account_id}",
        result=f"{'Temporary' if kind == 'TEMPORARY' else 'Permanent'} freeze {freeze_id}{until}.",
        bank=freeze.bank,
        documents=[action.params["basis"]],
        evidence=action.params.get("evidence", []),
    )


def _confirm_answered(file: CaseFile, action: OutboxAction, result: dict[str, Any]) -> None:
    """The bank answered a confirm request: the freeze is permanent now, or has ended."""
    freeze = next((f for f in file.freezes if f.freeze_id == action.params["freeze_id"]), None)
    if result.get("status") != "ACCEPTED":
        _rejected(file, action, result, "to confirm the freeze")
        if freeze and result.get("reason") == RejectionReason.FREEZE_ENDED:
            freeze.status = "LAPSED"
        return
    if freeze:
        freeze.kind, freeze.status = "PERMANENT", "ACTIVE"
        freeze.basis, freeze.expires_at = action.params["basis"], None
        file.note(
            "RESULT",
            f"The freeze on {taka(freeze.amount)} in {freeze.account_id} is now permanent",
            bank=freeze.bank,
            documents=[action.params["basis"]],
            evidence=action.params.get("evidence", []),
        )


def _release_answered(file: CaseFile, action: OutboxAction, result: dict[str, Any]) -> None:
    """The bank answered a release request."""
    freeze_id = action.params["freeze_id"]
    if result.get("status") != "ACCEPTED":
        _rejected(file, action, result, "to lift the freeze")
        return
    file.state.freezes_lifted.append(freeze_id)
    for freeze in file.freezes:
        if freeze.freeze_id == freeze_id:
            freeze.status = "RELEASED"
    file.note("RESULT", f"Freeze {freeze_id} was lifted", bank=_bank_of(file, action))


async def _approval_answered(file: CaseFile, action: OutboxAction, result: dict[str, Any]) -> None:
    """The bank approved or refused a large freeze. An approval becomes evidence."""
    amount, account_id = action.params["amount"], action.params["account_id"]
    if result.get("status") != "APPROVED":
        _rejected(file, action, result, f"approval for {taka(amount)}")
        return
    await file.add_evidence(
        result["evidence_id"],
        EvidenceKind.APPROVAL,
        account_id=account_id,
        facts={"amount": result.get("amount", amount)},
    )
    file.note(
        "RESULT",
        f"The bank approved a freeze of {taka(amount)}",
        bank=file.state.noted.get(f"bank:{account_id}"),
        evidence=[result["evidence_id"]],
    )


def _adopt_known_freezes(desk: CaseDesk, file: CaseFile, result: dict[str, Any]) -> None:
    """A bank may hold a freeze whose confirmation never reached us. Take it into the record."""
    known = {f.freeze_id for f in file.freezes}
    for request in result.get("requests", []):
        freeze_id = request.get("freeze_id")
        if request.get("status") != "ACCEPTED" or not freeze_id or freeze_id in known:
            continue
        sent = file.actions_of(
            "REQUEST_FREEZE", account_id=request["account_id"], amount=request["amount"]
        )
        if sent:
            store_freeze(desk, file, sent[-1], freeze_id, request["kind"], False)
