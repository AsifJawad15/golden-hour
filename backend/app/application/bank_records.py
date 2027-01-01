"""Bank records of one run, remembered so that we look up only what may have changed.

The city allows 10 requests a second for each run. History before tonight never changes,
so it is fetched once; a fresh look asks only for what happened since.
"""

import asyncio
from dataclasses import replace
from datetime import timedelta

from app.application.ports import City
from app.domain.models import CASH, Account, AccountTransfer, Transfer


class BankRecords:
    """Look-ups of one run with a memory. All bank facts reach the workflow through here."""

    def __init__(self, city: City, city_run_id: str) -> None:
        self._city = city
        self._run = city_run_id
        self._accounts: dict[str, Account] = {}
        self._histories: dict[str, dict[str, AccountTransfer]] = {}
        self._transfers: dict[str, Transfer] = {}

    async def transfer(self, ref: str) -> Transfer | None:
        """A transfer never changes once it has happened."""
        if ref not in self._transfers:
            found = await self._city.transfer(self._run, ref)
            if found is None:
                return None
            self._transfers[ref] = found
        return self._transfers[ref]

    async def account(self, account_id: str, fresh: bool = False) -> Account | None:
        """An account as its bank shows it. `fresh` asks the bank again for balance and freezes."""
        if fresh or account_id not in self._accounts:
            found = await self._city.account(self._run, account_id)
            if found is None:
                return None
            self._accounts[account_id] = found
        return self._accounts[account_id]

    async def history(self, account_id: str, fresh: bool = False) -> list[AccountTransfer]:
        """Transfers of an account, newest first."""
        known = self._histories.get(account_id)
        if known is None:
            rows = await self._city.account_transfers(self._run, account_id)
        elif fresh:
            newest = max((t.at for t in known.values()), default=None)
            since = newest - timedelta(minutes=1) if newest else None
            rows = await self._city.account_transfers(self._run, account_id, since)
        else:
            rows = []
        merged = {**(known or {}), **{t.ref: t for t in await self._reveal(rows, known or {})}}
        self._histories[account_id] = merged
        return sorted(merged.values(), key=lambda t: t.at, reverse=True)

    async def _reveal(
        self, rows: list[AccountTransfer], known: dict[str, AccountTransfer]
    ) -> list[AccountTransfer]:
        """A bank that isn't connected hides the other account. The transfer itself may not."""
        hidden = [
            t for t in rows if t.other is None and t.other_bank != CASH and t.ref not in known
        ]
        full = await asyncio.gather(*(self.transfer(t.ref) for t in hidden))
        revealed: dict[str, AccountTransfer] = {}
        for row, transfer in zip(hidden, full, strict=True):
            if transfer is not None:
                incoming = row.direction == "IN"
                other = transfer.from_account if incoming else transfer.to_account
                revealed[row.ref] = replace(row, other=other, memo=transfer.memo)
        return [
            revealed.get(t.ref)
            or known.get(t.ref)
            or (replace(t, other=CASH) if t.other_bank == CASH and t.other is None else t)
            for t in rows
        ]
