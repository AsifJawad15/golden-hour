"""A bank replaced a document in the middle of the night.

The new rule counts for this run only. Freezes made under the old one go under review and
end unless we confirm them under the new one, with the evidence it asks for.
"""

from typing import Any

from sqlalchemy import select

from app.application.case_desk import CaseDesk
from app.application.ports import CallContext, RuleChange
from app.domain.models import Bank, Policy
from app.infrastructure.db.tables import Case, FreezeRecord, Run


def _doubts(policy: Policy) -> list[str]:
    """What an officer should check about the way we read the new document."""
    if not policy.has_rules:
        return ["What exactly the new document asks for"]
    if policy.uncertain:
        return ["Whether we read every part of the new document right. No model could confirm it"]
    return []


async def take_in_rule_change(desk: CaseDesk, run: Run, event: dict[str, Any]) -> None:
    """Read the new document, mark the freezes under review and note it in their cases."""
    document = dict(event["document"])
    attachment = document.get("attachment")
    if attachment and not document.get("body"):
        document["pdf_bytes"] = await desk.city.download(run.city_run_id, attachment["url"])
    under_review = tuple(event.get("freezes_under_review", ()))
    change = RuleChange(
        bank=Bank(event["bank"]),
        withdrawn=event["withdrawn"],
        document=document,
        at=desk.city_now(run),
        freezes_under_review=under_review,
    )
    policy = await desk.library.apply_change(run.id, change, CallContext(run.id, urgent=True))

    async with desk.db.transaction() as session:
        cases = list(
            await session.scalars(
                select(Case.id).where(Case.run_id == run.id, Case.status == "OPEN")
            )
        )
        for freeze in await session.scalars(
            select(FreezeRecord).where(
                FreezeRecord.run_id == run.id, FreezeRecord.freeze_id.in_(under_review)
            )
        ):
            freeze.status = "UNDER_REVIEW"

    for case_id in cases:
        async with desk.open(run, case_id) as file:
            mine = [f for f in file.freezes if f.freeze_id in under_review]
            concerned = mine or any(f.bank == event["bank"] for f in file.freezes)
            if not concerned or not file.state.is_news(f"change:{document['id']}", "seen"):
                continue
            file.state.rule_changes += 1
            file.note(
                "RULE",
                f"{event['bank']} replaced {event['withdrawn']} with {document['id']}",
                detail=document["title"],
                reason="Freezes made under the old rule must be confirmed under the new one."
                if mine
                else "New requests must follow the new document.",
                result=f"{len(mine)} freeze(s) of this case are under review." if mine else "",
                status="OK" if policy.has_rules and not policy.uncertain else "UNSURE",
                bank=event["bank"],
                documents=[event["withdrawn"], document["id"]],
                unsure=_doubts(policy),
            )
