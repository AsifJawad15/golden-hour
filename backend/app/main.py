"""Puts the parts together. This is the only place that knows every part by name.

Start-up order matters: database, bank documents, first users, then the workers. The city
may send events from the first second; they are stored and wait until the workers run.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.errors import install_error_handlers
from app.api.events import create_events_router
from app.api.middleware import SecurityMiddleware
from app.api.router import build_api_router
from app.application.case_desk import CaseDesk
from app.application.handler import EventHandler
from app.config import Settings, get_settings
from app.infrastructure.city.client import CityClient
from app.infrastructure.db.session import Database
from app.infrastructure.documents.library import DocumentLibrary
from app.infrastructure.llm.reader import LlmReader
from app.infrastructure.llm.recorder import CallRecorder
from app.infrastructure.llm.router import build_router
from app.observability.logging import configure_logging
from app.seed import seed_first_users
from app.workers.clock import city_now
from app.workers.supervisor import Supervisor

log = logging.getLogger(__name__)
FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the whole service: database, city, models, workflow, workers and pages."""
    settings = settings or get_settings()
    configure_logging()
    db = Database(settings.database_url)
    http = httpx.AsyncClient()
    city = CityClient(settings.city_url, settings.city_key, settings.fingerprint_salt)
    recorder = CallRecorder(db)
    router = build_router(settings, http, recorder)
    reader = LlmReader(router)
    library = DocumentLibrary(db, reader)
    desk = CaseDesk(db, city, reader, library, city_now)
    handler = EventHandler(desk)
    supervisor = Supervisor(
        db,
        city,
        handler,
        handler.action_changed,
        city_url=settings.city_url,
        concurrency=settings.event_concurrency,
    )
    desk.actions_added = supervisor.wake_outbox

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        """Start the parts in order, and stop them in reverse when the service shuts down."""
        await library.load()
        await seed_first_users(db, settings)
        await supervisor.start()
        log.info("service started")
        yield
        await supervisor.stop()
        await recorder.drain()
        await city.close()
        await http.aclose()
        await db.close()

    app = FastAPI(title="Golden Hour", lifespan=lifespan, openapi_url=None)
    app.state.db = db
    app.state.settings = settings
    app.add_middleware(SecurityMiddleware, https=settings.cookie_secure)
    install_error_handlers(app)
    app.include_router(
        create_events_router(supervisor.store, settings.city_key, supervisor.wake_inbox)
    )
    app.include_router(build_api_router())

    async def health_snapshot() -> dict[str, Any]:
        """Everything an operator wants to see first when something is slow."""
        return {
            **await supervisor.health(),
            "database_connections": db.in_use(),
            "models_rest_seconds": router.resting(),
        }

    app.state.health_snapshot = health_snapshot  # the admin panel shows all of it

    @app.get("/health")
    async def health() -> JSONResponse:
        """Alive and able to work. The host sends traffic to a new version only after a 200.

        Anybody can ask, so the answer is only yes or no.
        """
        ok = (await supervisor.health())["ok"]
        return JSONResponse({"ok": ok}, status_code=200 if ok else 503)

    if FRONTEND.is_dir():
        _serve_frontend(app)
    return app


def _serve_frontend(app: FastAPI) -> None:
    """Serve the built React app from the same address as the API."""
    app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str) -> FileResponse:
        """Every other address is a screen of the single-page app."""
        file = (FRONTEND / path).resolve()
        if path and file.is_file() and file.is_relative_to(FRONTEND):
            return FileResponse(file)
        return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})


app = create_app()
