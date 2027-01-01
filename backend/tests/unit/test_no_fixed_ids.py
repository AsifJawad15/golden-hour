"""Nothing in the product may fit only one problem, person or account.

The judges play new problems with new ids. This test reads our own source and fails on any
id of a city account, transfer, customer, message, freeze, case or run. Bank documents such
as NB-C14 have a letter after the dash, so they are not caught: docstrings name them as
sources. An example of a format may stand in a comment that says "format example".
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CITY_ID = re.compile(r"(?<![A-Za-z0-9-])(?:TX|MSG|FZ|C|K|R|BC|DW|NB|OH|SK)-\d{3,}(?!\d)")
ALLOWED = re.compile(r"(?:#|//|/\*|\*|<!--).*format example", re.IGNORECASE)
PLACES = {"backend/app": {".py"}, "frontend/src": {".ts", ".tsx", ".js", ".jsx", ".css", ".json"}}


def fixed_ids(text: str) -> list[str]:
    """City ids in a text, with their line numbers."""
    return [
        f"line {number}: {found}"
        for number, line in enumerate(text.splitlines(), start=1)
        if not ALLOWED.search(line)
        for found in CITY_ID.findall(line)
    ]


@pytest.mark.parametrize("place", PLACES)
def test_the_product_contains_no_fixed_ids(place):
    offenders = {
        str(path.relative_to(ROOT)): found
        for path in (ROOT / place).rglob("*")
        if path.suffix in PLACES[place] and "node_modules" not in path.parts
        if (found := fixed_ids(path.read_text(encoding="utf-8")))
    }
    assert offenders == {}


def test_the_scan_recognises_ids_and_leaves_documents_alone():
    assert fixed_ids('pay("TX-1234567")') and fixed_ids("account == 'NB-0000'")
    assert not fixed_ids("# format example: TX-1234567")
    assert not fixed_ids("as circular NB-C14 and manual BC-M04 say")
    assert not fixed_ids("SHA-256, UTF-8, ABC-123 and max-width-100")
