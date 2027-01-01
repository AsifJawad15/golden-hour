"""Two small tools every worker loop uses: a wake-up call and a pool of running tasks."""

import asyncio
import logging
from collections.abc import Coroutine, Hashable
from contextlib import suppress
from typing import Any

from app.observability.redaction import safe_error

log = logging.getLogger(__name__)


class Signal:
    """Lets a loop sleep until there is work, but never longer than it asked for.

    The timeout is what makes this safe: a missed wake-up costs a second, never an event.
    """

    def __init__(self) -> None:
        """Starts without a pending wake-up."""
        self._event = asyncio.Event()

    def set(self) -> None:
        """Wakes the loop now, or makes its next wait return at once."""
        self._event.set()

    async def wait(self, seconds: float) -> None:
        """Returns when somebody called `set`, and after `seconds` at the latest."""
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await self._event.wait()
        self._event.clear()


class TaskPool:
    """Running tasks by key, so the same thing is never worked on twice at once."""

    def __init__(self) -> None:
        """Starts empty."""
        self._tasks: dict[Hashable, asyncio.Task[None]] = {}

    def __len__(self) -> int:
        """How many tasks are running."""
        return len(self._tasks)

    def __contains__(self, key: Hashable) -> bool:
        """Is this being worked on?"""
        return key in self._tasks

    def keys(self) -> list[Any]:
        """Everything that is being worked on."""
        return list(self._tasks)

    def start(self, key: Hashable, work: Coroutine[Any, Any, None]) -> None:
        """Runs `work` in the background. The caller makes sure that `key` is free."""
        task = asyncio.create_task(work)
        self._tasks[key] = task
        task.add_done_callback(lambda done: self._forget(key, done))

    async def drain(self, seconds: float) -> None:
        """Lets running work finish, then stops what is left. The database knows what to redo."""
        tasks = list(self._tasks.values())
        if not tasks:
            return
        _, unfinished = await asyncio.wait(tasks, timeout=seconds)
        for task in unfinished:
            task.cancel()
        await asyncio.gather(*unfinished, return_exceptions=True)

    def _forget(self, key: Hashable, task: asyncio.Task[None]) -> None:
        """Frees the key. An error that nobody caught is logged instead of disappearing."""
        self._tasks.pop(key, None)
        if not task.cancelled() and (error := task.exception()):
            log.error("background work failed", extra={"error": safe_error(error)})
