"""Puts the three parts of the portal API together under /api."""

from fastapi import APIRouter, Depends

from app.api import admin, auth, portal
from app.api.dependencies import refuse_foreign_writes
from app.api.errors import not_found


def build_api_router() -> APIRouter:
    """Everything the front end talks to.

    The app must set `app.state.db` and `app.state.settings`, and call
    `install_error_handlers`. The protection against foreign websites is attached here, so
    no endpoint can be added without it.
    """
    router = APIRouter(prefix="/api", dependencies=[Depends(refuse_foreign_writes)])
    router.include_router(auth.router)
    router.include_router(portal.router)
    router.include_router(admin.router)

    @router.get("/{path:path}", include_in_schema=False)
    async def unknown_address(path: str) -> None:
        """Must stay last. Otherwise the app would answer a mistyped API address with its
        web page, and the front end would try to read HTML as JSON."""
        raise not_found("address")

    return router
