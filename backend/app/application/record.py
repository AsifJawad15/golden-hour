"""Write what an investigation found into the case record, in words an officer can follow."""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.application.case_desk import CaseFile
from app.application.closing import frozen_by_accident, secured
from app.application.codec import assessment_text, reasons_to_json
from app.application.investigation import Picture
from app.application.wording import taka
from app.domain.models import BANK_NAMES, CASH, Band, EvidenceKind, Rulebook
from app.domain.signals import matching_corrections
from app.infrastructure.db.tables import Case, CaseAccount, CaseLink, MoneyHop

BAND_WORDS = {
    Band.HIGH: "very likely holds stolen money",
    Band.MIDDLE: "may hold stolen money, not sure",
    Band.LOW: "looks honest",
}


async def record_picture(file: CaseFile, picture: Picture) -> None:
    """Write the whole result of an investigation into the case record."""
    await _hops(file, picture)
    await _accounts(file, picture)
    await _trace_step(file, picture)
    await _link_shared_suspects(file, picture)
    _summary(file, picture)
    file.state.corrections_used = _corrections_used(picture)
    file.state.resting = dict(picture.trace.resting)


async def _hops(file: CaseFile, picture: Picture) -> None:
    """Store the money trail for the money map, replacing the earlier version."""
    await file.session.execute(delete(MoneyHop).where(MoneyHop.case_id == file.case.id))
    for hop in picture.trace.hops:
        t = hop.transfer
        file.session.add(
            MoneyHop(
                case_id=file.case.id,
                transfer_ref=t.ref,
                from_account=t.from_account,
                from_bank=t.from_bank,
                to_account=t.to_account,
                to_bank=t.to_bank,
                amount=t.amount,
                stolen_amount=hop.stolen_amount,
                depth=hop.depth,
                at=t.at,
            )
        )
        if t.to_account != CASH:
            await file.add_evidence(t.ref, EvidenceKind.TRACE, account_id=t.to_account)


async def _accounts(file: CaseFile, picture: Picture) -> None:
    """Store our judgement of every account, and note a step when it changed."""
    victim = picture.disputed[0]
    rows = [(victim.from_account, victim.from_bank, "VICTIM", None)]
    for account_id, seen in picture.assessments.items():
        role = "INNOCENT" if seen.band == Band.LOW else "SUSPECT"
        rows.append((account_id, picture.accounts[account_id].bank, role, seen))
    for account_id, bank, role, seen in rows:
        values = {
            "run_id": file.run.id,
            "bank": bank,
            "role": role,
            "stolen_resting": picture.trace.resting.get(account_id, 0) if seen else 0,
            "score": seen.score if seen else None,
            "band": seen.band if seen else None,
            "reasons": reasons_to_json(seen.reasons) if seen else [],
        }
        await file.session.execute(
            insert(CaseAccount)
            .values(case_id=file.case.id, account_id=account_id, **values)
            .on_conflict_do_update(
                index_elements=[CaseAccount.case_id, CaseAccount.account_id], set_=values
            )
        )
        await file.concerns(bank, "ACCOUNT")
        if seen is None:
            continue
        await file.add_evidence(account_id, EvidenceKind.ACCOUNT_CHECK, account_id=account_id)
        if file.state.is_news(f"account:{account_id}", f"{seen.band}:{seen.score}"):
            file.note(
                "ASSESSMENT",
                f"{account_id} {BAND_WORDS[seen.band]}",
                detail=assessment_text(seen),
                reason=f"Score {seen.score}: {seen.band.value.lower()} certainty",
                bank=bank,
                status="UNSURE" if seen.band == Band.MIDDLE else "OK",
                evidence=[h.transfer.ref for h in picture.arrivals(account_id)] + [account_id],
                unsure=list(seen.unsure),
                data={"score": seen.score, "band": seen.band},
            )


async def _trace_step(file: CaseFile, picture: Picture) -> None:
    """Note where the money is now, in one sentence, when that changed."""
    trace = picture.trace
    resting = {a: n for a, n in trace.resting.items() if n > 0}
    signature = f"{len(trace.hops)}:{sorted(resting.items())}:{trace.cashed_out}"
    if not file.state.is_news("trace", signature):
        return
    path = "; ".join(
        f"{h.transfer.from_account} sent {taka(h.stolen_amount)} to "
        f"{h.transfer.to_account if h.transfer.to_account != CASH else 'cash'} at "
        f"{h.transfer.at:%H:%M}"
        for h in trace.hops
    )
    places = ", ".join(f"{taka(n)} in {a}" for a, n in resting.items()) or "none left in accounts"
    file.note(
        "TRACE",
        f"Followed {taka(picture.stolen)} through {len(trace.hops)} transfer(s)",
        detail=path + ".",
        result=f"Now: {places}; {taka(trace.cashed_out)} taken out as cash.",
        evidence=[h.transfer.ref for h in trace.hops],
    )


def _summary(file: CaseFile, picture: Picture) -> None:
    """Update the numbers and the warning signs shown in the list of cases."""
    case = file.case
    case.stolen_amount = picture.stolen
    case.cashed_out_amount = picture.trace.cashed_out
    case.frozen_amount = sum(secured(file, picture, kind) for kind in ("PERMANENT", "TEMPORARY"))
    first = [
        picture.assessments[t.to_account]
        for t in picture.disputed
        if t.to_account in picture.assessments
    ]
    if first:
        strongest = max(first, key=lambda seen: seen.score)
        case.band, case.score = strongest.band, strongest.score
    case.title = _title(picture)
    unsure = [
        text
        for account_id, seen in picture.assessments.items()
        if _still_in_doubt(file, picture, account_id)
        for text in seen.unsure
    ]
    too_much = frozen_by_accident(file, picture)
    case.unsure = list(dict.fromkeys([*too_much, *picture.check.unsure, *unsure]))
    moving = sum(
        amount
        for account_id, amount in picture.trace.resting.items()
        if account_id in picture.suspects
    )
    case.urgent = not file.closed and moving > case.frozen_amount


def _still_in_doubt(file: CaseFile, picture: Picture, account_id: str) -> bool:
    """Doubts about an account matter while we are unsure of it, or its money isn't safe yet.

    An officer who sees "not sure" everywhere stops looking, so settled doubts stay in the
    timeline but leave the summary.
    """
    band = picture.assessments[account_id].band
    covered = sum(f.amount for f in file.holding(account_id))
    unsafe = picture.trace.resting.get(account_id, 0) > covered
    return band == Band.MIDDLE or (band == Band.HIGH and unsafe)


def _title(picture: Picture) -> str:
    """What happened, in one line that tells this case from the others."""
    if not picture.check.actionable or not picture.suspects:
        return "Reported as theft, but the records disagree"
    first = {t.to_account for t in picture.disputed}
    further = [a for a in picture.suspects if a not in first]
    banks = dict.fromkeys(picture.accounts[a].bank for a in (further or picture.suspects))
    places = " and ".join(", ".join(BANK_NAMES[b] for b in banks).rsplit(", ", 1))
    if further:
        return f"Stolen money passed on to {places}"
    if len(picture.disputed) > 1:
        return f"{len(picture.disputed)} stolen payments to {places}"
    return f"Stolen money sent to {places}"


def rule_sentence(rulebook: Rulebook, explanation: str) -> str:
    """The rule we used, and the documents we looked at and set aside."""
    aside = "; ".join(f"{doc}: {why.rstrip('.')}" for doc, why in rulebook.set_aside)
    return f"{explanation} Set aside: {aside}." if aside else explanation


def _corrections_used(picture: Picture) -> list[dict[str, str]]:
    """Which officer corrections shaped this case, for the portal to show."""
    used = []
    for account_id, seen in picture.assessments.items():
        effect = next((r.points for r in seen.reasons if r.code == "PAST_CORRECTION"), None)
        if effect is None:
            continue
        signs = [r.code for r in seen.reasons]
        known = picture.corrections[picture.accounts[account_id].bank]
        used += [
            {
                "reason": c.reason,
                "verdict": c.verdict,
                "from_case": c.case_id,
                "effect": f"{effect:+d} points on {account_id}",
            }
            for c in matching_corrections(signs, known)
        ]
    return used


async def _link_shared_suspects(file: CaseFile, picture: Picture) -> None:
    """Find other victims whose money also reached one of these suspects, at any step."""
    rows = await file.session.execute(
        select(CaseAccount.case_id, CaseAccount.account_id)
        .join(Case, Case.id == CaseAccount.case_id)
        .where(
            CaseAccount.run_id == file.run.id,
            CaseAccount.role == "SUSPECT",
            CaseAccount.account_id.in_(picture.suspects),
            Case.id != file.case.id,
            Case.disputed_transfer.is_distinct_from(file.case.disputed_transfer),
        )
    )
    await link_cases(file, tuple((case_id, account_id) for case_id, account_id in rows))


async def link_cases(file: CaseFile, links: tuple[tuple[uuid.UUID, str], ...]) -> None:
    """Connect cases, both ways, whose stolen money reached the same suspect account."""
    for other, account_id in links:
        for a, b in ((file.case.id, other), (other, file.case.id)):
            await file.session.execute(
                insert(CaseLink)
                .values(case_id=a, linked_case_id=b, account_id=account_id)
                .on_conflict_do_nothing()
            )
        if file.state.is_news(f"link:{other}", account_id):
            file.note(
                "LINK",
                "Linked to another victim's case",
                reason=f"Money from both victims reached {account_id}.",
                evidence=[account_id],
            )
