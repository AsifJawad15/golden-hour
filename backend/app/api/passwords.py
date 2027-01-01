"""Password hashing: Argon2id, away from the event loop.

One hash takes tens of milliseconds and 64 MB. The same process handles the live run,
so hashing happens in two dedicated threads: a burst of sign-ins then waits in line
instead of slowing the cases down or filling the memory.
"""

import asyncio
import secrets
from concurrent.futures import ThreadPoolExecutor

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()  # Argon2id with the library's current recommended cost
_threads = ThreadPoolExecutor(max_workers=2, thread_name_prefix="password")

# Checked when the email is unknown, so that answer takes as long as a wrong password.
_DECOY_HASH = _hasher.hash(secrets.token_urlsafe(16))


async def hash_password(password: str) -> str:
    """Turn a new password into the hash that we store."""
    return await asyncio.get_running_loop().run_in_executor(_threads, _hasher.hash, password)


async def password_matches(password: str, stored_hash: str | None) -> bool:
    """Compare with the stored hash, or with a decoy when there is no such user."""
    matches = await asyncio.get_running_loop().run_in_executor(
        _threads, _verify, stored_hash or _DECOY_HASH, password
    )
    return matches and stored_hash is not None


def _verify(stored_hash: str, password: str) -> bool:
    """The slow comparison itself. Runs in one of the two password threads."""
    try:
        return _hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False
