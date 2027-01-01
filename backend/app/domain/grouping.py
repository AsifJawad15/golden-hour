"""Decide which messages belong together.

A case is one matter: one theft, or one request about one freeze.

- Same stolen payment: the same case, whoever writes. A son and his mother report one theft.
- Another payment into the same suspect account: a case of its own, because each victim has
  their own loss and their own privacy. The cases are linked, so an officer sees the pattern.
- A matter that is already closed can't be reopened in the city, so it becomes a new case
  that points to the old one as its duplicate.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.domain.models import CASH


class PlacementKind(StrEnum):
    """Whether a message opens a case of its own or joins one."""

    NEW = "NEW"
    SAME = "SAME"


@dataclass(frozen=True, slots=True)
class OpenCase:
    """What grouping needs to know about a case in this run, open or closed."""

    key: str  # our case id
    closed: bool
    kind: str  # THEFT | RELEASE | OTHER
    disputed_transfer: str | None
    victim_account: str | None
    suspect_accounts: frozenset[str]
    frozen_accounts: frozenset[str]
    customer_ids: frozenset[str]
    related_transfers: frozenset[str] = frozenset()  # other payments of the same theft


@dataclass(frozen=True, slots=True)
class Placement:
    """Where a message belongs, with the reason for the record."""

    kind: PlacementKind
    case_key: str | None  # for SAME
    linked_to: tuple[tuple[str, str], ...] = ()  # (case key, shared suspect account)
    duplicate_of: str | None = None  # the same matter is in a case that is already closed
    why: str = ""


def place_report(
    disputed_transfer: str | None,
    suspect_account: str | None,
    customer_id: str,
    cases: Sequence[OpenCase],
) -> Placement:
    """Same transfer: same case. Another transfer into the same suspect: linked cases."""
    thefts = [c for c in cases if c.kind == "THEFT"]
    if disputed_transfer is None:
        own = [c for c in thefts if customer_id in c.customer_ids and not c.closed]
        if len(own) == 1:
            return _same(own[0], "The caller adds to the theft they already reported.")
        return Placement(PlacementKind.NEW, None, why="No known payment to compare with.")

    about_it = [
        c
        for c in thefts
        if disputed_transfer == c.disputed_transfer or disputed_transfer in c.related_transfers
    ]
    links = _links(suspect_account, (c for c in cases if c not in about_it))
    return _place(
        about_it,
        links,
        same="The same stolen payment is already being followed.",
        linked="Another victim paid the same suspect account.",
    )


def place_release(account_id: str | None, customer_id: str, cases: Sequence[OpenCase]) -> Placement:
    """The same person about the same freeze: same case. The freeze's own case is linked."""
    own = [
        c
        for c in cases
        if c.kind == "RELEASE"
        and customer_id in c.customer_ids
        and (account_id is None or account_id in c.frozen_accounts | c.suspect_accounts)
    ]
    return _place(
        own,
        _links(account_id, (c for c in cases if c not in own)),
        same="The same caller already asked about this freeze.",
        linked="The account is part of another case.",
    )


def _place(
    same_matter: Sequence[OpenCase], links: tuple[tuple[str, str], ...], same: str, linked: str
) -> Placement:
    """Join the open case about the same matter, else open one and point to related cases."""
    still_open = [c for c in same_matter if not c.closed]
    if still_open:
        return _same(still_open[0], same)
    if same_matter:
        why = "The same matter was already decided and closed."
        return Placement(PlacementKind.NEW, None, links, same_matter[-1].key, why)
    return Placement(PlacementKind.NEW, None, links, why=linked if links else "A new matter.")


def _same(case: OpenCase, why: str) -> Placement:
    """Put the message into a case that already exists."""
    return Placement(PlacementKind.SAME, case.key, why=why)


def _links(account: str | None, cases: Iterable[OpenCase]) -> tuple[tuple[str, str], ...]:
    """Cases that share an account. Cash is no account: everybody uses it."""
    if account in (None, CASH):
        return ()
    return tuple(
        (c.key, account) for c in cases if account in c.suspect_accounts | c.frozen_accounts
    )
