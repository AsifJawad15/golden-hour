"""Slows down password guessing, per email and per address.

Kept in memory: the service is one process, and after a restart an attacker merely gets
a few more tries. An attempt is counted before the password is checked and taken back
when it was right, so that many guesses at the same moment can't slip past the limit.
"""

import time
from collections import OrderedDict, deque
from collections.abc import Callable

WINDOW_SECONDS = 300
TRIES_PER_EMAIL = 8
TRIES_PER_ADDRESS = 40  # a whole bank office can share one address
MAX_KEYS = 10_000  # the oldest are forgotten, so made-up emails can't fill the memory


class LoginThrottle:
    """Remembers the times of recent tries and says when somebody has to wait."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """`clock` can be replaced, so that tests don't have to wait for real minutes."""
        self._clock = clock
        self._tries: OrderedDict[str, deque[float]] = OrderedDict()

    def try_login(self, email: str, address: str) -> int:
        """Count one attempt. Returns 0 if it may go on, or the seconds to wait."""
        return self._count({f"email:{email}": TRIES_PER_EMAIL, **_from(address)})

    def try_signup(self, address: str) -> int:
        """Signing up costs a password hash too, so it shares the limit per address."""
        return self._count(_from(address))

    def was_right(self, email: str, address: str) -> None:
        """The password was correct: forget this email's tries, and one of the address."""
        self._tries.pop(f"email:{email}", None)
        tries = self._tries.get(f"address:{address}")
        if tries:
            tries.pop()

    def _count(self, limits: dict[str, int]) -> int:
        """Count one try for every key, unless one of them is already at its limit."""
        now = self._clock()
        wait = max(self._wait(key, limit, now) for key, limit in limits.items())
        if wait == 0:
            for key in limits:
                self._tries.setdefault(key, deque()).append(now)
                self._tries.move_to_end(key)
            while len(self._tries) > MAX_KEYS:
                self._tries.popitem(last=False)
        return wait

    def _wait(self, key: str, limit: int, now: float) -> int:
        """Seconds until this key may try again. Forgets tries that are older than the window."""
        tries = self._tries.get(key)
        while tries and tries[0] <= now - WINDOW_SECONDS:
            tries.popleft()
        if not tries or len(tries) < limit:
            return 0
        return int(tries[0] + WINDOW_SECONDS - now) + 1


def _from(address: str) -> dict[str, int]:
    """The limit that applies to one address."""
    return {f"address:{address}": TRIES_PER_ADDRESS}
