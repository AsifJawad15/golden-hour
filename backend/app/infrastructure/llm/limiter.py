"""Keeps us under a model's requests per minute, and lets possible thefts go first.

Free keys allow a handful of calls a minute. A burst of questions must not use them up
just before a theft arrives, so the last few places of every minute are for urgent calls.
Nobody waits long: when the wait is too long, the router asks another model instead.
"""

import asyncio
import time
from collections import deque
from collections.abc import Callable

WINDOW_SECONDS = 60.0
RESERVED_SHARE = 5  # one place in five is kept for urgent calls
CHECK_AGAIN_SECONDS = 0.05


class MinuteLimiter:
    """Counts one model's calls in the last sixty seconds."""

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        """The clock can be replaced, so tests need not wait a minute."""
        self._limit = max(1, per_minute)
        self._reserved = self._limit // RESERVED_SHARE
        self._clock = clock
        self._starts: deque[float] = deque()
        self._urgent_waiting = 0

    async def enter(self, *, urgent: bool, patience: float) -> bool:
        """Takes a place, waiting at most `patience` seconds. False = no place in time."""
        give_up_at = self._clock() + patience
        self._urgent_waiting += urgent
        try:
            while (pause := self._pause(urgent)) > 0:
                if self._clock() + pause > give_up_at:
                    return False
                await asyncio.sleep(min(pause, CHECK_AGAIN_SECONDS))
            self._starts.append(self._clock())
            return True
        finally:
            self._urgent_waiting -= urgent

    def _pause(self, urgent: bool) -> float:
        """Seconds until this call may start; 0 when it may start now."""
        now = self._clock()
        while self._starts and now - self._starts[0] >= WINDOW_SECONDS:
            self._starts.popleft()
        places = self._limit if urgent else self._limit - self._reserved
        if len(self._starts) >= places:
            return self._starts[len(self._starts) - places] + WINDOW_SECONDS - now
        return CHECK_AGAIN_SECONDS if self._urgent_waiting and not urgent else 0.0
