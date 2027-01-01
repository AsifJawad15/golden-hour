"""Ask a caller for one of the nine fixed things, once, and only while there is time."""

from datetime import timedelta

from app.application.case_desk import CaseFile
from app.application.wording import ASK_WORDS
from app.domain.models import CallerInfo

ASK_TAKES = timedelta(minutes=5)

# Any answer counts as the caller's statement. Try the most telling question first.
STATEMENT_QUESTIONS = (
    CallerInfo.HOW_IT_HAPPENED,
    CallerInfo.AMOUNT_AND_TIME,
    CallerInfo.RECIPIENT,
    CallerInfo.RECENT_ACTIVITY,
)


async def ask(file: CaseFile, info: CallerInfo, why: str, message_id: str | None = None) -> bool:
    """Ask one question, once per caller. False when it was asked before or time is short."""
    if file.run.ends_at and file.now + ASK_TAKES > file.run.ends_at:
        return False
    target = message_id or file.messages[0].city_message_id
    return await file.act(
        "ASK_CALLER",
        {"info": info.value, "message_id": target},
        key=f"ask:{info}:{target}",
        title=f"Asked the caller for {ASK_WORDS[info]}",
        reason=why,
    )


async def ask_for_statement(file: CaseFile, why: str) -> bool:
    """Ask the next question until one is answered. False when none is left to ask."""
    for info in STATEMENT_QUESTIONS:
        asked = file.actions_of("ASK_CALLER", info=info.value)
        if not asked:
            return await ask(file, info, why)
        if any(a.status != "DONE" and a.status != "FAILED" for a in asked):
            return True  # still waiting for this one
        if any((a.result or {}).get("status") in ("AVAILABLE", "LATER") for a in asked):
            return True  # answered, or promised for later
    return False


def waiting_for(file: CaseFile, info: CallerInfo) -> bool:
    """Is an answer to this question still possible?"""
    return any(
        a.status in ("QUEUED", "STARTED", "UNKNOWN") or (a.result or {}).get("status") == "LATER"
        for a in file.actions_of("ASK_CALLER", info=info.value)
    )
