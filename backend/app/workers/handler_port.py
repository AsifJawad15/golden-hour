"""What the workers need from the workflow.

The workers decide *when* something is handled and how often it is tried. The workflow
decides *what* happens. Everything here can be called more than once for the same event
or action, because a crash can come between doing the work and writing down that it is done.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Protocol

from app.infrastructure.db.tables import InboxEvent, Run


class Handler(Protocol):
    """The workflow, as the workers see it."""

    async def handle(self, run: Run, event: InboxEvent) -> None:
        """Called for every stored event. Raise to have it tried again.

        For an ACTION_RESULT the `OutboxAction` is already DONE and holds the result.
        Calls for different events run side by side, so the workflow locks per case.
        """
        ...

    async def tick(self, run: Run) -> None:
        """Called every few seconds while the run is going, never twice at once for one run."""
        ...


# Called with OutboxAction.id when an action became UNKNOWN or FAILED, or when its result
# was found by asking instead of arriving as an event. Repeated after a restart.
ActionChanged = Callable[[uuid.UUID], Awaitable[None]]
