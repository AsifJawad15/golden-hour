"""Takes the text layer out of a PDF, when it has one.

Text costs far fewer tokens than pages, and its digits cannot be misread. Scans and photos
have no text layer, or only a few stray characters; those go to the model as a file.
"""

import asyncio
import io
import logging
from collections.abc import Iterator
from typing import Any

from pypdf import PageObject, PdfReader

log = logging.getLogger(__name__)

LARGEST_PDF_BYTES = 10 * 1024 * 1024
MOST_PAGES = 40
LEAST_LETTERS = 40  # fewer than this is a page number or a stamp, not a text layer
A_FULL_TEXT = 400  # letters on a page that speaks for itself, whatever pictures it shows
A_SCAN_PIXELS = 400_000  # a photographed page is larger than this, a logo is smaller


def looks_like_pdf(content: bytes) -> bool:
    """A cheap look at the first bytes and the size, before anything opens the file."""
    return b"%PDF-" in content[:1024] and len(content) <= LARGEST_PDF_BYTES


async def text_layer(content: bytes) -> str | None:
    """The document's own text, if that is all it says. None when a page is only a picture.

    A typed cover page may lie on top of a scanned police report. Its text alone would look
    complete and the report would be lost, so such a file goes to the model as a whole.
    """
    text, has_pictures = await asyncio.to_thread(_extract, content)
    return None if has_pictures else text


async def typed_part(content: bytes) -> str | None:
    """The text of the typed pages only. Better than nothing when no model can see the rest."""
    text, _ = await asyncio.to_thread(_extract, content)
    return text


def _extract(content: bytes) -> tuple[str | None, bool]:
    """The text, and whether a page hides more in a picture. Runs in a thread, as it blocks."""
    try:
        pages = PdfReader(io.BytesIO(content)).pages[:MOST_PAGES]
        texts = [page.extract_text(extraction_mode="layout") for page in pages]
        has_pictures = any(_is_picture(page, text) for page, text in zip(pages, texts, strict=True))
    except Exception as error:  # a stranger's file can break the parser in any way
        log.info("pdf has no usable text", extra={"reason": type(error).__name__})
        return None, False
    text = "\n\n".join(text.strip("\n") for text in texts)
    return (text if _letters(text) >= LEAST_LETTERS else None), has_pictures


def _letters(text: str) -> int:
    """How many letters of any script."""
    return sum(char.isalpha() for char in text)


def _is_picture(page: PageObject, text: str) -> bool:
    """A scan, perhaps with a stamp or a caption. A page of text with a logo is not one."""
    letters = _letters(text)
    if letters >= A_FULL_TEXT:
        return False
    largest = max(_picture_sizes(page.get("/Resources")), default=0)
    return largest >= A_SCAN_PIXELS or (largest > 0 and letters < LEAST_LETTERS)


def _picture_sizes(resources: Any, depth: int = 3) -> Iterator[int]:
    """The pixels of every picture a page uses, also inside the forms some scanners wrap it in.

    Read from the file's own tables. Opening the pictures would need another library.
    """
    resources = resources.get_object() if resources else {}
    objects = resources.get("/XObject")
    for name in (objects := objects.get_object()) if objects else ():
        item = objects[name].get_object()
        if item.get("/Subtype") == "/Image":
            yield int(item.get("/Width", 0)) * int(item.get("/Height", 0))
        elif item.get("/Subtype") == "/Form" and depth:
            yield from _picture_sizes(item.get("/Resources"), depth - 1)
