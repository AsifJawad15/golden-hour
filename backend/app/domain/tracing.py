"""Follow stolen money from account to account."""

from collections.abc import Mapping, Sequence

from app.domain.models import AccountTransfer, Trace, Transfer


def trace_money(
    disputed: Transfer,
    histories: Mapping[str, Sequence[AccountTransfer]],
    max_depth: int = 6,
) -> Trace:
    """Follow the disputed transfer as far as the known histories reach.

    `trace.unexplored` lists accounts that received stolen money but whose transfers
    are not in `histories` yet. Callers fetch those and call again until it is empty.
    """
    raise NotImplementedError
