"""Behind a proxy, a visitor must not be able to invent the address we count guesses for."""

import re
from pathlib import Path

import pytest
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

DOCKERFILE = Path(__file__).resolve().parents[3] / "Dockerfile"
# Only the last stage runs. A value that is set in an earlier one is gone by then, and without it
# all visitors would share one address and one limit: seen live, found by an audit.
RUNNING_STAGE = re.split(r"^FROM ", DOCKERFILE.read_text("utf-8"), flags=re.M)[-1]
TRUSTED = re.search(r"^ENV TRUSTED_PROXIES=(\S+)$", RUNNING_STAGE, re.M)[1]


@pytest.mark.parametrize(
    ("connection", "header", "seen"),
    [
        ("100.64.0.7", "203.0.113.9", "203.0.113.9"),
        ("100.64.0.7", "1.2.3.4, 203.0.113.9", "203.0.113.9"),  # the visitor added 1.2.3.4
        ("100.64.0.7", "1.2.3.4, 203.0.113.9, 10.0.0.5", "203.0.113.9"),
        ("198.51.100.1", "1.2.3.4", "198.51.100.1"),  # not our proxy: its word counts nothing
    ],
)
async def test_an_invented_address_is_not_believed(connection: str, header: str, seen: str):
    found = []

    async def app(scope, receive, send):
        found.append(scope["client"][0])

    scope = {
        "type": "http",
        "client": (connection, 1),
        "scheme": "http",
        "headers": [(b"x-forwarded-for", header.encode())],
    }
    await ProxyHeadersMiddleware(app, trusted_hosts=TRUSTED)(scope, None, None)
    assert found == [seen]
