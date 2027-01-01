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
    frozen: int | None = None,
) -> None:
    """Close the case in the city and in our records, and log what it cost.

    `frozen` is the stolen money that freezes hold. Without it, all held money is counted.
    """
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
    held = sum(f.amount for f in file.holding())
    case.frozen_amount = held if frozen is None else frozen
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


def secured(file: CaseFile, picture: Picture, kind: str) -> int:
    """How much of the stolen money freezes of this kind really hold.

    Money can leave while a bank decides. Then a freeze holds more than is left of the stolen
    money, and only the stolen part counts. A freeze under review is not safe yet.
    """
    total = 0
    for account_id in {f.account_id for f in file.holding()}:
        mine = file.holding(account_id)
        for_good = sum(f.amount for f in mine if f.kind == "PERMANENT" and f.status == "ACTIVE")
        resting = picture.trace.resting.get(account_id, 0)
        safe = min(for_good, resting)
        held = min(sum(f.amount for f in mine), resting)
        total += safe if kind == "PERMANENT" else held - safe
    return total


def frozen_by_accident(file: CaseFile, picture: Picture) -> list[str]:
    """Say openly when a freeze holds money that is not the stolen money."""
    doubts = []
    for account_id in {f.account_id for f in file.holding()}:
        frozen = sum(f.amount for f in file.holding(account_id))
        extra = frozen - picture.trace.resting.get(account_id, 0)
        if extra > 0:
            doubts.append(
                f"{taka(extra)} more than the stolen money is frozen in {account_id}, because "
                "money left while the bank was deciding. The bank should lower that freeze."
            )
    return doubts


def what_became_of_freezes(file: CaseFile, on_its_way: bool) -> tuple[str, list[str]]:
    """The truth about our freezes when a report is rejected, and what an officer must do."""
    if stuck := file.holding():
        places = ", ".join(f"{taka(f.amount)} in {f.account_id} ({f.freeze_id})" for f in stuck)
        text = f"We asked to lift our own freeze, but it still holds {places}."
        return text, [f"An officer must lift the freeze on {places}"]
    if on_its_way:
        text = "A freeze request had no answer yet when the night ended."
        return text, ["Whether the bank placed a freeze after all. If so, it must be lifted"]
    if file.freezes:
        return "Our own freeze was lifted again.", []
    return "No money was frozen.", []


async def close_as_duplicate(desk: CaseDesk, file: CaseFile, why: str) -> None:
    """Another case already deals with this theft: say so kindly and stop."""
    claims = file.claims()
    mine, claim = claims[0]
    owns_it = file.case.victim_account is None or file.case.victim_account in mine.customer_accounts
    other = claim.on_behalf_of_other or not owns_it
    await close(
        desk,
        file,
        Outcome.DUPLICATE,
        to_caller_text=to_caller("ON_BEHALF" if other else "ALREADY_HANDLED", claim.language),
        report="The same theft is already handled in another case of tonight.",
        why=why,
    )


def theft_caller_text(file: CaseFile, picture: Picture, outcome: Outcome) -> str:
    """Only the account's owner may hear amounts (City Notice 2, 2.3)."""
    language = caller_language(file)
    owner_account = picture.disputed[0].from_account
    owners = [owner_account in m.customer_accounts for m in file.messages]
    if not any(owners):
        return to_caller("ON_BEHALF", language)
    if not all(owners):
        return to_caller("SHARED_CASE", language)
    for_good = secured(file, picture, "PERMANENT")
    for_now = secured(file, picture, "TEMPORARY")
    if outcome == Outcome.LOST and for_now:
        return to_caller("TEMPORARY", language, stolen=picture.stolen, frozen=for_now)
    text = to_caller(outcome, language, stolen=picture.stolen, frozen=for_good)
    if for_now:
        text += " " + to_caller("TEMPORARY", language, frozen=for_now)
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
