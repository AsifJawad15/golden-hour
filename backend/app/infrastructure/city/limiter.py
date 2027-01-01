"""Keeps us under the city's limit of 10 requests a second.

The city counts each run separately, and bank documents outside a run separately again,
so each of those gets its own limiter. We aim a little lower than the limit because
requests can bunch up on the way; the client also retries when the city says SLOW_DOWN.
"""

import asyncio
from collections import deque


class RateLimiter:
    """At most `limit` requests in any `window` seconds. Urgent ones go first.

    A freeze must not stand in line behind fifty look-ups, so look-ups give way while
    an urgent request waits.
    """

    def __init__(self, limit: int = 9, window: float = 1.1) -> None:
        """The defaults stay just under the city's 10 requests in 1 second."""
        self._limit = limit
        self._window = window
        self._sent: deque[float] = deque()
        self._urgent_waiting = 0

    async def wait(self, *, urgent: bool = False) -> None:
        """Returns when the caller may send its request, and counts that request."""
        self._urgent_waiting += urgent
        try:
            while True:
                pause = self._pause()
                must_give_way = self._urgent_waiting > 0 and not urgent
                if pause <= 0 and not must_give_way:
                    self._sent.append(asyncio.get_running_loop().time())
                    return
                await asyncio.sleep(max(pause, 0.01))
        finally:
            self._urgent_waiting -= urgent

    def _pause(self) -> float:
        """Seconds until the next request may leave; 0 when it may leave now."""
        now = asyncio.get_running_loop().time()
        while self._sent and now - self._sent[0] >= self._window:
            self._sent.popleft()
        if len(self._sent) < self._limit:
            return 0.0
        return self._window - (now - self._sent[0])
