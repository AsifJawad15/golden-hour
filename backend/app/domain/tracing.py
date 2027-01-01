"""Follow stolen money from account to account.

Stolen money stays stolen when it moves (CN-03, 1.2), so each Taka is followed until it
rests in an account or leaves as cash. The trace is a small replay: all known transfers
are put in time order and played through the accounts once. That one pass handles splits,
paths that meet again, circles and repeated rows, and it always ends.

Money has no name on it, so we need fair rules for mixed accounts:

- What arrived first leaves first. Mules pass money on fast, so a large payment out of an
  account soon after the arrival is that money, not the owner's savings.
- Another material payment that was already waiting tonight (usually another victim's)
  stands in line before ours. Once it has been passed on, the small cut that stays behind
  is settled and no longer stands in line.
- Small ordinary spending is the owner's own, as far as the owner's own money covers it.
  Unless most of an arrival leaves within the hour to many new people: then the small payments
  are the stolen money, cut into pieces, whatever the owner had saved before.
- Money that a freeze holds cannot leave. What goes out of a frozen account afterwards is
  money the freeze didn't catch, or the owner's own.

For every account: stolen in = stolen out + stolen resting. The total can never exceed the
disputed amount. Each request is for stolen money that is in the account when we ask. If some
of it leaves while the bank decides, the freeze can hold more than is left; closing.py says so.
"""

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import groupby
from types import MappingProxyType

from app.domain.history import (
    MANY_PAYEES,
    MOST_OF_IT,
    WITHIN_THE_HOUR,
    material_floor,
    party,
)
from app.domain.models import CASH, AccountTransfer, Direction, Hop, Trace, Transfer

# How long before the theft another victim's money can already be waiting: one evening.
WAITING_WINDOW = timedelta(hours=6)
# A lot of which at most this share is left counts as passed on: the rest is the mule's cut.
SETTLED_SHARE = 0.15
# Steps we follow the money. The longest seen was 3, and every step costs the thief time too.
LONGEST_TRAIL = 10
# Stands for an account that a bank doesn't name. The part after it is the transfer's ref.
UNKNOWN_ACCOUNT = "UNKNOWN:"
# For each account its freezes: the time from which one was active, and the amount it holds.
Holds = Mapping[str, Sequence[tuple[datetime, int]]]
NO_HOLDS: Holds = MappingProxyType({})


def trace_money(
    disputed: Transfer,
    histories: Mapping[str, Sequence[AccountTransfer]],
    max_depth: int = LONGEST_TRAIL,
    holds: Holds = NO_HOLDS,
) -> Trace:
    """Follow the disputed transfer as far as the known histories reach.

    `trace.unexplored` lists accounts that received stolen money but whose transfers
    are not in `histories` yet. Callers fetch those and call again until it is empty.
    """
    return trace_all((disputed,), histories, max_depth, holds)


def trace_all(
    disputed: Sequence[Transfer],
    histories: Mapping[str, Sequence[AccountTransfer]],
    max_depth: int = LONGEST_TRAIL,
    holds: Holds = NO_HOLDS,
) -> Trace:
    """Follow several payments of one theft together, so money that merges is added up.

    Each hop is listed once, in time order. Money that reaches `max_depth` is reported as
    resting there: it is the last place we can vouch for. If one disputed payment is made
    out of another, it is the same money and is counted once.

    `holds` are the freezes that hold money now. Stolen money that was in the account when
    a freeze began stays there, up to its amount. Name each freeze once, also if renewed,
    and leave out freezes that lapsed or were released: their money can leave again.
    """
    if not disputed:
        return Trace(hops=())
    start = min(t.at for t in disputed) - WAITING_WINDOW
    floor = material_floor(min(t.amount for t in disputed))
    replay = _Replay(
        disputed={t.ref for t in disputed},
        floor=floor,
        max_depth=max_depth,
        own={account: floor + _saved(rows, start) for account, rows in histories.items()},
        scattered=frozenset().union(*(_scattered(h, start, floor) for h in histories.values())),
    )
    moves = [t for t in _all_transfers(disputed, histories) if t.at >= start]
    freezes = sorted((since, account, held) for account in holds for since, held in holds[account])
    for now, same_minute in groupby(sorted(moves, key=lambda t: (t.at, t.ref)), lambda t: t.at):
        # A transfer in the very minute of a freeze is taken to have left just before it: we
        # must not promise the victim money that may already be gone.
        while freezes and freezes[0][0] < now:
            _, account, held = freezes.pop(0)
            replay.hold(account, held)
        for move in _arrivals_first(list(same_minute)):
            replay.play(move)
    return replay.result(explored=histories.keys())


def unresolved_transfers(trace: Trace) -> tuple[str, ...]:
    """Refs of hops whose receiver the bank didn't name. Looking up the transfer may tell."""
    return tuple(
        h.transfer.ref for h in trace.hops if h.transfer.to_account.startswith(UNKNOWN_ACCOUNT)
    )


# --- The replay -------------------------------------------------------------------------


@dataclass(slots=True)
class _Lot:
    """One material arrival in an account, and what is left of it."""

    amount: int
    left: int
    stolen: int  # the part of `left` that is stolen
    depth: int  # hops since the theft; 0 when nothing in it is stolen
    held: int = 0  # the part of `stolen` that a freeze keeps here

    @property
    def settled(self) -> bool:
        """True once the money was passed on and only the mule's cut is left."""
        return self.left <= SETTLED_SHARE * self.amount


@dataclass(slots=True)
class _Replay:
    """The state of all accounts while the transfers are played through them."""

    disputed: set[str]
    floor: int
    max_depth: int
    own: dict[str, int]  # money of the owner that we can explain
    scattered: frozenset[str] = frozenset()  # small payments that are pieces of the loot
    lots: dict[str, list[_Lot]] = field(default_factory=lambda: defaultdict(list))
    hops: list[Hop] = field(default_factory=list)
    cashed_out: int = 0

    def play(self, move: Transfer) -> None:
        """Carry out one transfer and note how much of it was stolen."""
        source, target = move.from_account, move.to_account
        if move.ref in self.disputed:
            self._draw(source, move.amount)  # if it was stolen before, don't count it twice
            stolen, depth = move.amount, 1
        elif (
            move.amount < self.floor
            and move.ref not in self.scattered
            and self._own(source) >= move.amount
        ):
            self.own[source] -= move.amount
            stolen, depth = 0, 0
        else:
            stolen, depth = self._draw(source, move.amount)

        if stolen:
            self.hops.append(Hop(move, stolen, depth))
        if target == CASH:
            self.cashed_out += stolen
        elif stolen or move.amount >= self.floor:
            self.lots[target].append(_Lot(move.amount, move.amount, stolen, depth))
        else:
            self.own[target] = self._own(target) + move.amount

    def hold(self, account: str, amount: int) -> None:
        """Begin a freeze: pin down the stolen money that is here now, oldest first.

        Only what is here now. Money that arrives later can still run through the account.
        """
        for lot in self.lots[account]:
            caught = min(amount, lot.stolen - lot.held)
            lot.held += caught
            amount -= caught

    def result(self, explored: Collection[str]) -> Trace:
        """Sum up where the stolen money is now, and whose transfers we still need."""
        resting = {a: sum(lot.stolen for lot in lots) for a, lots in self.lots.items()}
        receivers = [h.transfer.to_account for h in self.hops if h.depth < self.max_depth]
        return Trace(
            hops=tuple(self.hops),
            resting={account: amount for account, amount in resting.items() if amount},
            cashed_out=self.cashed_out,
            unexplored=tuple(
                account
                for account in dict.fromkeys(receivers)
                if account != CASH
                and account not in explored
                and not account.startswith(UNKNOWN_ACCOUNT)
            ),
        )

    def _own(self, account: str) -> int:
        """We can't see opening balances, so everyone gets the benefit of one small payment."""
        return self.own.setdefault(account, self.floor)

    def _draw(self, account: str, amount: int) -> tuple[int, int]:
        """Take `amount` out of an account: how much of it is stolen, and its new depth."""
        if account == CASH:
            return 0, 0
        reachable = [
            lot
            for lot in self.lots[account]
            if lot.left and not (lot.stolen and lot.depth >= self.max_depth)
        ]
        # `sorted` is stable, so within each group the oldest arrival stays first.
        stolen, depths = 0, []
        for lot in sorted(reachable, key=lambda lot: lot.settled):
            taken = min(lot.left - lot.held, amount)
            stolen_part = min(lot.stolen - lot.held, taken)
            lot.left -= taken
            lot.stolen -= stolen_part
            amount -= taken
            if stolen_part:
                stolen += stolen_part
                depths.append(lot.depth)
        self.own[account] = max(0, self._own(account) - amount)
        return stolen, min(depths, default=-1) + 1


def _saved(history: Sequence[AccountTransfer], start: datetime) -> int:
    """What an owner put aside before tonight, as far as we can see.

    Skyline shows only tonight and busy shops are cut off at 200 rows, so this is a lower
    bound. It only decides about small payments, never about large ones.
    """
    earlier = {t.ref: t for t in history if t.at < start}.values()
    return max(0, sum(t.amount if t.direction == Direction.IN else -t.amount for t in earlier))


def _scattered(history: Sequence[AccountTransfer], start: datetime, floor: int) -> frozenset[str]:
    """Small payments by which an account spread what it had just received over many people.

    The same rule as for the score (`signals.py`): at least four new payees within the hour,
    and most of the arrived money gone. Somebody who was paid and then bought a few small
    things keeps the benefit of the doubt.
    """
    rows = {t.ref: t for t in history}.values()
    known = {party(t) for t in rows if t.at < start}
    tonight = [t for t in rows if t.at >= start]
    arrivals = [t for t in tonight if t.direction == Direction.IN and t.amount >= floor]
    largest = max((t.amount for t in arrivals), default=0)
    to_new_people = [
        t
        for t in tonight
        if t.direction == Direction.OUT and not t.dealt_before and party(t) not in known
    ]
    pieces: set[str] = set()
    # Each arrival is looked at by itself. Money that came in later, or from somebody else, can't
    # change what was done with this one. Arrivals that are small next to it prove nothing.
    for arrival in arrivals:
        onward = [t for t in to_new_people if arrival.at <= t.at <= arrival.at + WITHIN_THE_HOUR]
        small = [t for t in onward if t.amount < floor and party(t) not in (CASH, None)]
        many = len({party(t) for t in small}) >= MANY_PAYEES
        most = sum(t.amount for t in onward) >= MOST_OF_IT * arrival.amount
        if many and most and 2 * arrival.amount >= largest:
            pieces |= {t.ref for t in small}
    return frozenset(pieces)


# --- Putting the banks' views together --------------------------------------------------


def _all_transfers(
    disputed: Sequence[Transfer], histories: Mapping[str, Sequence[AccountTransfer]]
) -> list[Transfer]:
    """Each transfer once, as seen from outside.

    Two banks can show the same transfer. Where one of them hides the other account, the
    history it appears in still tells us one side, so the two views complete each other.
    """
    banks = {t.to_account: t.to_bank for t in disputed}
    banks |= {t.from_account: t.from_bank for t in disputed}
    views: dict[str, list[tuple[str, AccountTransfer]]] = defaultdict(list)
    for owner, rows in histories.items():
        for seen in rows:
            views[seen.ref].append((owner, seen))
            if other := party(seen):
                banks[other] = seen.other_bank

    found = {t.ref: t for t in disputed}
    for ref, seen_by in views.items():
        if ref not in found:
            found[ref] = _from_outside(seen_by, banks)
    return list(found.values())


def _from_outside(
    seen_by: Sequence[tuple[str, AccountTransfer]], banks: Mapping[str, str]
) -> Transfer:
    """Combine the views of one transfer. A hidden side gets a placeholder account."""
    first = seen_by[0][1]
    ends: dict[Direction, str] = {}
    end_banks: dict[Direction, str] = {}
    for owner, seen in seen_by:
        mine = seen.direction
        theirs = Direction.IN if mine == Direction.OUT else Direction.OUT
        ends[mine] = owner
        end_banks.setdefault(mine, banks.get(owner, ""))
        end_banks[theirs] = seen.other_bank
        if other := party(seen):
            ends.setdefault(theirs, other)
    unknown = f"{UNKNOWN_ACCOUNT}{first.ref}"
    return Transfer(
        ref=first.ref,
        at=first.at,
        amount=first.amount,
        memo=next((seen.memo for _, seen in seen_by if seen.memo), ""),
        from_account=ends.get(Direction.OUT, unknown),
        from_bank=end_banks[Direction.OUT],
        to_account=ends.get(Direction.IN, unknown),
        to_bank=end_banks[Direction.IN],
    )


def _arrivals_first(same_minute: list[Transfer]) -> list[Transfer]:
    """Order transfers of one minute so that money arrives before it is passed on.

    Bank times have no seconds. A chain can run through three accounts in one minute, so
    an account pays out only when nothing else is on its way to it. A circle has no such
    order; then the lowest ref goes first, which keeps the result the same every time.
    """
    waiting, ordered = list(same_minute), []
    while waiting:
        on_their_way = {t.to_account for t in waiting if t.to_account != t.from_account} - {CASH}
        ready = [t for t in waiting if t.from_account not in on_their_way] or waiting[:1]
        ordered += ready
        waiting = [t for t in waiting if t not in ready]
    return ordered
