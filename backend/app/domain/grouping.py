"""Decide which messages belong together."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


class PlacementKind(StrEnum):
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


@dataclass(frozen=True, slots=True)
class Placement:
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
    raise NotImplementedError


def place_release(account_id: str | None, customer_id: str, cases: Sequence[OpenCase]) -> Placement:
    raise NotImplementedError
