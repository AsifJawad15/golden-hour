"""Builds small PDFs for tests, page by page: typed text, a scan, or both."""

import zlib
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Page:
    """`scan` is the picture as grey pixels with its width, or None for a page without one."""

    text: str = ""
    scan: tuple[bytes, int] | None = None


def blank_scan(width: int = 800, height: int = 1_000) -> tuple[bytes, int]:
    """A grey picture of this size."""
    return b"\x80" * (width * height), width


def make_pdf(*pages: Page) -> bytes:
    """A whole PDF file with these pages."""
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # the list of pages, filled in at the end
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    kids = []
    for page in pages:
        content, resources = b"", b"/Font << /F 3 0 R >>"
        if page.scan:
            pixels, width = page.scan
            about = b"/Type /XObject /Subtype /Image /ColorSpace /DeviceGray /BitsPerComponent 8 "
            about += b"/Filter /FlateDecode /Width %d /Height %d" % (width, len(pixels) // width)
            objects.append(_stream(zlib.compress(pixels), about))
            content += b"q 560 0 0 700 20 20 cm /I Do Q "
            resources += b" /XObject << /I %d 0 R >>" % len(objects)
        for n, line in enumerate(page.text.splitlines()):
            content += b"BT /F 11 Tf 40 %d Td (%s) Tj ET " % (770 - 14 * n, line.encode("latin-1"))
        objects.append(_stream(content))
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << %s >> /Contents %d 0 R >>" % (resources, len(objects))
        )
        kids.append(b"%d 0 R" % len(objects))
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(kids), len(kids))
    return _file(objects)


def _stream(content: bytes, about: bytes = b"") -> bytes:
    """One object that carries bytes."""
    return b"<< %s /Length %d >>\nstream\n%s\nendstream" % (about, len(content), content)


def _file(objects: list[bytes]) -> bytes:
    """Numbers the objects and adds the table that says where each one starts."""
    out, starts = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        starts.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % start for start in starts)
    size = len(objects) + 1
    return out + (
        b"xref\n0 %d\n0000000000 65535 f \n%strailer << /Size %d /Root 1 0 R >>\n"
        b"startxref\n%d\n%%%%EOF" % (size, table, size, len(out))
    )
