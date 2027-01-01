"""Build the picture of a theft: follow the money and weigh every account on the way.

Looking and judging happen together. When an account turns out to be honest, the trail
ends there: what an honest shop does with its takings is not our business.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.application.case_desk import CaseFile
from app.application.ports import RuleLibrary
from app.domain.models import (
    CASH,
    Account,
    AccountTransfer,
    Assessment,
    Band,
    Bank,
    Rulebook,
    Trace,
    Transfer,
)
from app.domain.report_check import ReportCheck
from app.domain.rulebook import resolve_rulebook
from app.domain.signals import (
    MANY_PAYEES,
    MIDDLE_FROM,
    OTHER_VICTIMS,
    AccountContext,
    PastCorrection,
    assess_account,
)
from app.domain.tracing import trace_all
from app.infrastructure.db.tables import Case, CaseAccount, Correction


@dataclass(slots=True)
class Picture:
    """Everything one investigation found: the trail, the accounts and our judgement of each."""

    disputed: list[Transfer]
    check: ReportCheck
    trace: Trace
    accounts: dict[str, Account] = field(default_factory=dict)
    histories: dict[str, list[AccountTransfer]] = field(default_factory=dict)
    assessments: dict[str, Assessment] = field(default_factory=dict)
    rulebooks: dict[Bank, Rulebook] = field(default_factory=dict)
    corrections: dict[Bank, tuple[PastCorrection, ...]] = field(default_factory=dict)

    @property
    def stolen(self) -> int:
        """The full amount of this theft, over all its payments."""
        return sum(t.amount for t in self.disputed)

    @property
    def suspects(self) -> list[str]:
        """Accounts worth acting on, nearest to the victim first."""
        return [a for a, seen in self.assessments.items() if seen.band != Band.LOW]

    def arrivals(self, account_id: str) -> tuple:
        """The transfers that brought stolen money into this account."""
        return tuple(h for h in self.trace.hops if h.transfer.to_account == account_id)


async def investigate(
    file: CaseFile, library: RuleLibrary, disputed: list[Transfer], check: ReportCheck
) -> Picture:
    """Follow the disputed payments and judge every account the money reached."""
    policies = await library.policies(file.run.id)
    holds = _holds(file)
    picture = Picture(disputed, check, trace_all(disputed, {}, holds=holds))
    known: dict[str, list[AccountTransfer]] = {}  # what the tracer may follow

    # Each round reads the accounts the money newly reached, so the trail grows hop by hop.
    while to_read := [a for a in picture.trace.unexplored if a not in known and a != CASH]:
        found = await asyncio.gather(*(_read(file, account_id) for account_id in to_read))
        for account_id, (account, history) in zip(to_read, found, strict=True):
            if account is None:
                known[account_id] = []
                continue
            picture.accounts[account_id] = account
            picture.histories[account_id] = history
            if account.bank not in picture.rulebooks:
                picture.rulebooks[account.bank] = resolve_rulebook(account.bank, policies, file.now)
            seen = await _assess(file, picture, account_id)
            picture.assessments[account_id] = seen
            known[account_id] = history if seen.band != Band.LOW else []
        picture.trace = trace_all(disputed, known, holds=holds)

    # Second pass: now we also know where each account sent the money on to.
    for account_id in list(picture.assessments):
        if picture.assessments[account_id].band != Band.LOW:
            picture.assessments[account_id] = await _assess(file, picture, account_id)
    return picture


def _holds(file: CaseFile) -> dict[str, list[tuple[datetime, int]]]:
    """From when this case's own freezes keep how much money in each account.

    Frozen money can't leave, so what goes out afterwards is not the stolen money.
    """
    holds: dict[str, list[tuple[datetime, int]]] = {}
    for freeze in file.holding():
        holds.setdefault(freeze.account_id, []).append((freeze.created_at, freeze.amount))
    return holds


async def _read(file: CaseFile, account_id: str) -> tuple[Account | None, list[AccountTransfer]]:
    """Read one account and its transfers, as they are right now."""
    account = await file.records.account(account_id, fresh=True)
    if account is None:
        return None, []
    return account, await file.records.history(account_id, fresh=True)


async def _assess(file: CaseFile, picture: Picture, account_id: str) -> Assessment:
    """Gather what is known around one account and let the scorecard judge it."""
    account = picture.accounts[account_id]
    arrivals = picture.arrivals(account_id)
    upstream = {h.transfer.from_account for h in arrivals if h.depth > 1}
    onward = {
        h.transfer.to_account
        for h in picture.trace.hops
        if h.transfer.from_account == account_id and h.transfer.to_account in picture.accounts
    }
    rulebook = picture.rulebooks[account.bank]
    if account.bank not in picture.corrections:
        picture.corrections[account.bank] = await _corrections(file, account.bank)
    context = AccountContext(
        now=file.now,
        arrivals=arrivals,
        report_reasons=picture.check.reasons,
        story_points=file.state.story_points,
        story_why=file.state.story_why,
        upstream_is_suspect=any(
            a in picture.assessments and picture.assessments[a].band == Band.HIGH for a in upstream
        ),
        upstream_scattered=any(_receivers(picture, a) >= MANY_PAYEES for a in upstream),
        other_reports=await _other_reports(file, account_id),
        usual_activity=rulebook.usual_activity,
        next_accounts={a: picture.accounts[a] for a in onward},
        corrections=picture.corrections[account.bank],
        already_held=bool(file.holding(account_id)),
    )
    return assess_account(account, picture.histories[account_id], context)


def _receivers(picture: Picture, sender: str) -> int:
    """To how many accounts this one sent stolen money on. Cash is not an account."""
    hops = (h.transfer for h in picture.trace.hops)
    return len({t.to_account for t in hops if t.from_account == sender} - {CASH})


async def _other_reports(file: CaseFile, account_id: str) -> int:
    """Independent victims in this run whose money also reached this account.

    Another case counts only if it suspects the account on its own. Otherwise two weak cases
    would raise each other: each would be the other's only proof.
    """
    rows = await file.session.execute(
        select(Case.victim_account, CaseAccount.score, CaseAccount.reasons)
        .join(CaseAccount, CaseAccount.case_id == Case.id)
        .where(
            CaseAccount.run_id == file.run.id,
            CaseAccount.account_id == account_id,
            CaseAccount.role == "SUSPECT",
            Case.id != file.case.id,
            Case.victim_account.is_not(None),
            Case.victim_account != (file.case.victim_account or ""),
        )
    )
    return len({victim for victim, score, reasons in rows if _stands_alone(score, reasons)})


def _stands_alone(score: int | None, reasons: list[dict[str, Any]] | None) -> bool:
    """Would this account still be suspect without the reports of other victims?"""
    borrowed = sum(r["points"] for r in reasons or [] if r["code"] in OTHER_VICTIMS)
    return (score or 0) - borrowed >= MIDDLE_FROM


async def _corrections(file: CaseFile, bank: Bank) -> tuple[PastCorrection, ...]:
    """What this bank's officers taught us. One bank's view never steers another's accounts."""
    rows = await file.session.scalars(
        select(Correction)
        .where(Correction.bank == bank, Correction.case_id != file.case.id)
        .order_by(Correction.created_at.desc())
        .limit(50)
    )
    return tuple(
        PastCorrection(str(c.id), c.verdict, c.reason, tuple(c.signals), str(c.case_id))
        for c in rows
    )
