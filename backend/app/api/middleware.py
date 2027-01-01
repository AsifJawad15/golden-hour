"""Security headers on every answer, and a size limit on what people send to the portal.

Written as plain ASGI so that it costs next to nothing and doesn't buffer any answer.
"""

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY_BYTES = 64_000  # the largest thing an officer sends is a notice

# The front end is a Vite build from our own address: no inline script, no other origin.
# Inline styles stay allowed because chart libraries position elements with them.
_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)

_HEADERS = {
    "Content-Security-Policy": _POLICY,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


class SecurityMiddleware:
    """`https` adds HSTS. Only set it where the site really is served over HTTPS."""

    def __init__(self, app: ASGIApp, https: bool = False) -> None:
        """Prepare the headers once; they are the same for every answer."""
        self.app = app
        self.headers = dict(_HEADERS)
        if https:
            self.headers["Strict-Transport-Security"] = "max-age=31536000"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Refuse what is too large, and add the headers to whatever the app answers."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_api = scope["path"].startswith("/api/")

        async def send_with_headers(message: Message) -> None:
            """Passes the answer on, adding our headers just before it starts."""
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(self.headers)
                if is_api:  # case data must not stay in a shared computer's cache
                    headers["Cache-Control"] = "no-store"
            await send(message)

        if is_api and _is_too_large(Headers(scope=scope)):
            refusal = JSONResponse(
                {"error": "TOO_LARGE", "message": "This is too long to send."}, status_code=413
            )
            await refusal(scope, receive, send_with_headers)
            return
        await self.app(scope, receive, send_with_headers)


def _is_too_large(headers: Headers) -> bool:
    """A body without a stated length is refused as well: browsers always state it."""
    if "transfer-encoding" in headers:
        return True
    length = headers.get("content-length", "0")
    return not length.isdigit() or int(length) > MAX_BODY_BYTES
