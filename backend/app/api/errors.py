"""One shape for every error: {"error": "CODE", "message": "a sentence for a person"}.

The code is for programs, the sentence is for the screen. Neither ever contains what the
user typed, a database message or a stack trace; those go to our own log only.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

log = logging.getLogger(__name__)

_CODE_BY_STATUS = {404: "NOT_FOUND", 405: "WRONG_METHOD"}


class ApiError(Exception):
    """An error we expect and can explain. Raise it anywhere; the handler below answers."""

    def __init__(
        self, status: int, code: str, message: str, headers: dict[str, str] | None = None
    ) -> None:
        """`code` is for programs, `message` is the sentence on the screen."""
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


def not_found(what: str) -> ApiError:
    """Also the answer when something exists but is not for this viewer."""
    return ApiError(404, "NOT_FOUND", f"We can't find this {what}.")


def install_error_handlers(app: FastAPI) -> None:
    """Teach the app to answer every kind of error in the one agreed shape."""

    @app.exception_handler(ApiError)
    async def known_error(_: Request, error: ApiError) -> JSONResponse:
        """Errors we raised ourselves."""
        return _answer(error.status, error.code, error.message, error.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_: Request, error: RequestValidationError) -> JSONResponse:
        """A field that is missing or wrong. Names the field, never repeats what was typed."""
        first = error.errors()[0]
        field = ".".join(str(part) for part in first["loc"][1:]) or "request"
        return _answer(422, "INVALID_INPUT", f"{field}: {first['msg']}")

    @app.exception_handler(HTTPException)
    async def framework_error(_: Request, error: HTTPException) -> JSONResponse:
        """Errors of the framework itself, such as an unknown address."""
        code = _CODE_BY_STATUS.get(error.status_code, "HTTP_ERROR")
        return _answer(error.status_code, code, str(error.detail), error.headers)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, error: Exception) -> JSONResponse:
        """A bug. The details go to our log, and the user only learns that it failed."""
        log.error("request failed", exc_info=error, extra={"path": request.url.path})
        return _answer(500, "INTERNAL_ERROR", "Something went wrong on our side. Try again.")


def _answer(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    """Build the JSON answer for an error."""
    return JSONResponse({"error": code, "message": message}, status_code=status, headers=headers)
