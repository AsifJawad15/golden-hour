"""Takes the text layer out of a PDF, when it has one.

Text costs far fewer tokens than pages, and its digits cannot be misread. Scans and photos
have no text layer, or only a few stray characters; those go to the model as a file.
"""

import asyncio
import io
import logging

from pypdf import PdfReader

log = logging.getLogger(__name__)

LARGEST_PDF_BYTES = 10 * 1024 * 1024
MOST_PAGES = 40
LEAST_LETTERS = 40  # fewer than this is a page number or a stamp, not a text layer


def looks_like_pdf(content: bytes) -> bool:
    """A cheap look at the first bytes and the size, before anything opens the file."""
    return b"%PDF-" in content[:1024] and len(content) <= LARGEST_PDF_BYTES


async def text_layer(content: bytes) -> str | None:
    """The document's own text, or None when it is a picture or cannot be opened."""
    return await asyncio.to_thread(_extract, content)


def _extract(content: bytes) -> str | None:
    """Reads the text in a worker thread, because parsing blocks."""
    try:
        reader = PdfReader(io.BytesIO(content))
        pages = [page.extract_text(extraction_mode="layout") for page in reader.pages[:MOST_PAGES]]
    except Exception as error:  # a stranger's file can break the parser in any way
        log.info("pdf has no usable text", extra={"reason": type(error).__name__})
        return None
    text = "\n\n".join(page.strip("\n") for page in pages)
    return text if sum(char.isalpha() for char in text) >= LEAST_LETTERS else None
