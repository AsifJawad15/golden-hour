"""The portal API alone, on port 8001, for building the front end.

It has no city, no workers and no language model, only the sample cases. Fill the database
first (see tests/support/sample_data.py), then, from the backend folder:

  python -m scripts.dev_portal
  python -m scripts.dev_portal --database-url <another development database>
"""

import argparse
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app.api.errors import install_error_handlers
from app.api.middleware import SecurityMiddleware
from app.api.router import build_api_router
from app.config import Settings
from app.infrastructure.db.session import Database

# Not "localhost": Windows tries IPv6 first and loses 2 seconds on every new connection.
DEFAULT_DATABASE = "postgresql+asyncpg://golden:golden@127.0.0.1:5440/golden_portal_dev"


def create_dev_app(settings: Settings) -> FastAPI:
    """The portal API with its security parts, set up as in app/main.py."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Open the database when the server starts and close it when it stops."""
        app.state.db = Database(settings.database_url)
        yield
        await app.state.db.close()

    app = FastAPI(title="Golden Hour portal (development)", lifespan=lifespan, docs_url=None)
    app.state.settings = settings

    async def health_snapshot() -> dict[str, bool]:
        """There are no loops here, so there is nothing more to tell."""
        return {"ok": True}

    app.state.health_snapshot = health_snapshot
    app.add_middleware(SecurityMiddleware)
    install_error_handlers(app)
    app.include_router(build_api_router())

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Shows that the server is up."""
        return {"status": "ok"}

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Serve only the portal API.")
    parser.add_argument("--database-url", default=DEFAULT_DATABASE)
    parser.add_argument("--port", type=int, default=8001)
    arguments = parser.parse_args()
    development = Settings(_env_file=None, database_url=arguments.database_url)
    uvicorn.run(create_dev_app(development), host="127.0.0.1", port=arguments.port)
