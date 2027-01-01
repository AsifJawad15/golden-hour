"""Close a case: an outcome, a message to the caller and a report to the bank."""

import logging

from sqlalchemy import func, select

from app.application.case_desk import CaseDesk, CaseFile
from app.application.investigation import Picture
from app.application.ports import CityError
from app.application.wording import OUTCOME_WORDS, taka, to_caller
from app.domain.models import CASH, Band, Language, Outcome
from app.infrastructure.db.tables import LlmCall

log = logging.getLogger(__name__)

ALREADY_OVER = ("CASE_CLOSED", "RUN_FINISHED")


def caller_language(file: CaseFile) -> Language:
    """The language and script to answer in: that of the first message."""
    claims = file.claims()
    return claims[0][1].language if claims else Language.ENGLISH


async def close(
    desk: CaseDesk,
    file: CaseFile,
    outcome: Outcome,
    *,
    to_caller_text: str,
    report: str,
    why: str,
    unsure: list[str] | None = None,
) -> None:
    """Close the case in the city and in our records, and log what it cost."""
    evidence = list(dict.fromkeys(e.evidence_id for e in file.evidence))
    try:
        await desk.city.close_case(
            file.run.city_run_id,
            file.case.city_case_id,
            outcome,
            to_caller_text,
            report,
            evidence,
        )
    except CityError as error:
        if error.code not in ALREADY_OVER:
            raise
        if error.code == "RUN_FINISHED":
            unsure = [
                *(unsure if unsure is not None else file.case.unsure),
                "The night ended before this case could be closed in the city.",
            ]
    case = file.case
    case.status, case.outcome, case.closed_at = "CLOSED", outcome, file.now
    case.message_to_caller, case.report_to_bank = to_caller_text, report
    case.urgent = False
    case.frozen_amount = sum(f.amount for f in file.holding())
    if unsure is not None:
        case.unsure = unsure
    calls, cost = await llm_cost(file)
    file.note(
        "CLOSE",
        f"Closed: {OUTCOME_WORDS[outcome]}",
        reason=why,
        result=report,
        evidence=evidence,
        unsure=list(case.unsure),
        data={"outcome": outcome, "llm_calls": calls, "llm_cost_usd": cost},
    )
    log.info(
        "case closed",
        extra={
            "run": file.run.city_run_id,
            "case": case.city_case_id,
            "outcome": str(outcome),
            "llm_calls": calls,
            "cost_usd": cost,
        },
    )


async def llm_cost(file: CaseFile) -> tuple[int, str]:
    """How many model calls this case needed, and their estimated cost in US dollars."""
    calls, cost = (
        await file.session.execute(
            select(func.count(), func.coalesce(func.sum(LlmCall.cost_usd), 0)).where(
                LlmCall.case_id == file.case.id
            )
        )
    ).one()
    return calls, f"{cost:.6f}"


def theft_outcome(picture: Picture, secured: int) -> Outcome:
    """RECOVERED, PARTIAL or LOST, by how much is frozen for good."""
    if secured >= picture.stolen:
        return Outcome.RECOVERED
    return Outcome.PARTIAL if secured > 0 else Outcome.LOST


def theft_caller_text(file: CaseFile, picture: Picture, outcome: Outcome, temporary: int) -> str:
    """Only the account's owner may hear amounts (City Notice 2, 2.3)."""
    language = caller_language(file)
    owner_account = picture.disputed[0].from_account
    owners = [owner_account in m.customer_accounts for m in file.messages]
    if not any(owners):
        return to_caller("ON_BEHALF", language)
    if not all(owners):
        return to_caller("SHARED_CASE", language)
    secured = sum(f.amount for f in file.holding() if f.kind == "PERMANENT")
    if outcome == Outcome.LOST and temporary:
        return to_caller("TEMPORARY", language, stolen=picture.stolen, frozen=temporary)
    text = to_caller(outcome, language, stolen=picture.stolen, frozen=secured)
    if temporary:
        text += " " + to_caller("TEMPORARY", language, frozen=temporary)
    return text


def theft_report(file: CaseFile, picture: Picture, outcome: Outcome) -> str:
    """For the bank's officer: what happened, what we did, on which rule, and the doubts."""
    first = picture.disputed[0]
    refs = ", ".join(t.ref for t in picture.disputed)
    lines = [
        f"{OUTCOME_WORDS[outcome]}. {taka(picture.stolen)} left {first.from_account} "
        f"at {first.at:%H:%M} ({refs})."
    ]
    route = [
        f"{taka(h.stolen_amount)} to "
        f"{h.transfer.to_account if h.transfer.to_account != CASH else 'cash'} ({h.transfer.ref})"
        for h in picture.trace.hops
    ]
    lines.append("Route: " + "; ".join(route) + ".")
    for freeze in file.freezes:
        lines.append(
            f"{freeze.kind.capitalize()} freeze {freeze.freeze_id}: {taka(freeze.amount)} in "
            f"{freeze.account_id} under {freeze.basis}, now {freeze.status.lower()}."
        )
    for account_id, seen in picture.assessments.items():
        top = sorted(seen.reasons, key=lambda r: -abs(r.points))[:3]
        because = "; ".join(r.text.rstrip(".") for r in top)
        verdict = {Band.HIGH: "suspect", Band.MIDDLE: "suspect, not sure", Band.LOW: "honest"}
        lines.append(f"{account_id} judged {verdict[seen.band]} (score {seen.score}): {because}.")
    if picture.trace.cashed_out:
        lines.append(f"{taka(picture.trace.cashed_out)} was taken out as cash.")
    if file.case.unsure:
        lines.append("Not sure about: " + " ".join(file.case.unsure))
    return "\n".join(lines)
