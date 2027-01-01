"""One connection pool for the process, and a helper for units of work."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

# A look at a case keeps its connection while a model thinks, and needs a second one for the
# bank's rules and for the cost. With 8 events at once that is 16. The portal and the answer that
# the city expects within 5 seconds must never wait behind them. Postgres allows 100.
POOL_SIZE, POOL_OVERFLOW = 20, 20


class Database:
    """The connection pool, shared by the whole process."""

    def __init__(self, url: str) -> None:
        self.engine: AsyncEngine = create_async_engine(
            url,
            pool_size=POOL_SIZE,
            max_overflow=POOL_OVERFLOW,
            pool_pre_ping=True,
            hide_parameters=True,  # errors must not carry message texts into the log
        )
        self._sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        """Everything inside commits together, or nothing does."""
        async with self._sessions() as session, session.begin():
            yield session

    def in_use(self) -> dict[str, int]:
        """Connections that are busy now, and how many there can be at most."""
        return {"busy": self.engine.pool.checkedout(), "most": POOL_SIZE + POOL_OVERFLOW}

    async def close(self) -> None:
        """Close all connections when the service stops."""
        await self.engine.dispose()
