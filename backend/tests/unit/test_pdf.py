"""A file must be read as a whole: a typed cover page must not hide the scan behind it."""

import httpx
import pytest

from app.application.ports import CallContext
from app.domain.models import CallerInfo
from app.infrastructure.llm.pdf import text_layer, typed_part
from app.infrastructure.llm.reader import LlmReader
from tests.llm.fakes import FakeGemini, gemini_answer
from tests.support.pdf_files import Page, blank_scan, make_pdf

LETTER = "To the bank. The general diary entry TX-7654321 is attached on the next page.\n"
COVER = Page(LETTER)
SCAN = Page(scan=blank_scan())


@pytest.mark.parametrize(
    ("pages", "text_is_enough"),
    [
        ((COVER,), True),
        ((Page(LETTER * 8),), True),
        ((Page(LETTER * 8, scan=blank_scan()),), True),  # a full page speaks for itself
        ((Page(LETTER * 2, scan=blank_scan(120, 60)),), True),  # a letter with a logo
        ((COVER, Page()), True),  # an empty last page hides nothing
        ((SCAN,), False),
        ((COVER, SCAN), False),  # the case that was missed
        ((SCAN, COVER), False),
        ((Page("Scanned with an app", scan=blank_scan()),), False),
        ((Page(LETTER, scan=blank_scan()),), False),  # a caption above a photographed page
    ],
)
async def test_the_text_alone_is_used_only_when_it_says_everything(
    pages: tuple[Page, ...], text_is_enough: bool
) -> None:
    assert (await text_layer(make_pdf(*pages)) is not None) == text_is_enough


async def test_a_police_report_behind_a_cover_page_is_seen_by_the_model() -> None:
    answer = {
        "kind": "POLICE_REPORT", "readable": True, "summary": "A police report about 50,000 Tk.",
        "transcript": "GD. Transaction TX-1234567, amount 50,000 Tk", "account_ids": [],
        "transfer_refs": ["TX-1234567"], "amounts": [50_000], "dates": [], "names": [],
        "warnings": [],
    }  # fmt: skip
    fake = FakeGemini(first=[gemini_answer(answer)])
    facts = await LlmReader(fake.router()).read_file(
        make_pdf(COVER, SCAN), CallerInfo.POLICE_REPORT, CallContext()
    )
    assert "inlineData" in fake.sent(), "the whole file is sent, not only the typed words"
    assert (facts.transfer_refs, facts.amounts) == (("TX-1234567",), (50_000,))


async def test_without_a_model_the_typed_page_still_counts() -> None:
    fake = FakeGemini(first=[httpx.Response(500)], second=[httpx.Response(500)])
    facts = await LlmReader(fake.router(total_seconds=3)).read_file(
        make_pdf(COVER, SCAN), None, CallContext()
    )
    assert facts.transfer_refs == ("TX-7654321",)
    assert await typed_part(make_pdf(SCAN)) is None
