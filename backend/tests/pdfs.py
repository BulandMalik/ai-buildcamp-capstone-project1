"""Tiny PDFs generated in code for tests. Never use the (private) datasheet fixtures."""

from __future__ import annotations

import hashlib
import io
from collections.abc import Sequence

import pypdfium2 as pdfium

from procurement_app.library.adapters.outbound.pdfium.lock import PDFIUM_LOCK

_PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")
_FILE_ID = b"0123456789abcdef"
_PERMISSIONS = -4  # everything allowed


def make_pdf(pages: int = 1) -> bytes:
    """A valid, unencrypted PDF with `pages` blank pages."""
    out = io.BytesIO()
    with PDFIUM_LOCK:  # pdfium is not thread-safe; share the app's lock
        document = pdfium.PdfDocument.new()
        for _ in range(pages):
            document.new_page(200, 200)
        document.save(out)
        document.close()
    return out.getvalue()


def _rc4(key: bytes, data: bytes) -> bytes:
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) % 256
        state[i], state[j] = state[j], state[i]
    out = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + state[i]) % 256
        state[i], state[j] = state[j], state[i]
        out.append(byte ^ state[(state[i] + state[j]) % 256])
    return bytes(out)


def _pad(password: bytes) -> bytes:
    return (password + _PAD)[:32]


def make_encrypted_pdf(user_password: str = "") -> bytes:
    """A one-page PDF with the standard security handler (RC4 40 bit, revision 2).

    With an empty `user_password` pdfium opens it but reports a security handler (the
    "owner password only" case); with a real one, loading needs the password.
    """
    user = user_password.encode()
    owner_entry = _rc4(
        hashlib.md5(_pad(b"owner-secret"), usedforsecurity=False).digest()[:5], _pad(user)
    )
    key_input = (
        _pad(user) + owner_entry + _PERMISSIONS.to_bytes(4, "little", signed=True) + _FILE_ID
    )
    key = hashlib.md5(key_input, usedforsecurity=False).digest()[:5]
    user_entry = _rc4(key, _PAD)

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>",
        b"<< /Filter /Standard /V 1 /R 2 /P %d /O <%s> /U <%s> >>"
        % (_PERMISSIONS, owner_entry.hex().encode(), user_entry.hex().encode()),
    ]
    body = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, content in enumerate(objects, start=1):
        offsets.append(len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (number, content)
    xref_at = len(body)
    body += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        body += b"%010d 00000 n \n" % offset
    file_id = _FILE_ID.hex().encode()
    body += b"trailer\n<< /Size %d /Root 1 0 R /Encrypt 4 0 R /ID [<%s> <%s>] >>\n" % (
        len(objects) + 1,
        file_id,
        file_id,
    )
    body += b"startxref\n%d\n%%%%EOF\n" % xref_at
    return bytes(body)


# ---------------------------------------------------------------- PDFs for the parser tests


def _assemble(objects: list[bytes]) -> bytes:
    """A PDF from numbered objects (1 is the catalog); writes the xref table."""
    body = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, content in enumerate(objects, start=1):
        offsets.append(len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (number, content)
    xref_at = len(body)
    body += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        body += b"%010d 00000 n \n" % offset
    body += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref_at,
    )
    return bytes(body)


def _text_bitmap(text: str, width: int, height: int, font_size: int) -> bytes:
    """Dark text on a white grayscale bitmap, as raw bytes (one byte per pixel)."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("L", (width, height), 255)
    ImageDraw.Draw(image).text(
        (20, height // 4), text, fill=0, font=ImageFont.load_default(size=font_size)
    )
    return image.tobytes()


def _image_object(pixels: bytes, width: int, height: int) -> bytes:
    import zlib

    packed = zlib.compress(pixels)
    return (
        b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray "
        b"/BitsPerComponent 8 /Filter /FlateDecode /Length %d >>\nstream\n%s\nendstream"
        % (width, height, len(packed), packed)
    )


def _page_with(content: bytes, with_image: bool, size: tuple[int, int] = (612, 792)) -> list[bytes]:
    """Objects for a one-page PDF: Helvetica as /F1, optionally one image as /Im1 (object 6)."""
    xobject = b"/XObject << /Im1 6 0 R >> " if with_image else b""
    return [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> %s>> >>" % (size[0], size[1], xobject),
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]


def make_raster_label_pdf(body_text: str, label_text: str) -> bytes:
    """A born-digital page (real text layer) with a picture of `label_text` on it.

    The label exists only as pixels, like a pinout drawing with printed pin names: only OCR
    can read it.
    """
    width, height = 600, 160
    content = (
        b"BT /F1 14 Tf 72 700 Td (%s) Tj ET\n" % body_text.encode("latin-1")
        + b"q 360 0 0 96 120 420 cm /Im1 Do Q"
    )
    pixels = _text_bitmap(label_text, width, height, 56)
    return _assemble([*_page_with(content, True), _image_object(pixels, width, height)])


def make_scanned_pdf(text: str) -> bytes:
    """A one-page PDF with no text layer: the page is one picture of `text`."""
    width, height = 1224, 400
    content = b"q 612 0 0 200 0 400 cm /Im1 Do Q"
    pixels = _text_bitmap(text, width, height, 90)
    return _assemble([*_page_with(content, True), _image_object(pixels, width, height)])


def make_text_pdf(
    words: Sequence[tuple[str, float, float]],
    *,
    size: tuple[int, int] = (612, 792),
    rotate: int = 0,
    font_size: int = 12,
    symbol_words: Sequence[tuple[str, float, float]] | None = None,
) -> bytes:
    """A one-page PDF with real text: each `(text, x, y)` is set in Helvetica with its
    baseline origin at (x, y) in PDF points (bottom-left origin). `symbol_words` use the
    Adobe Symbol font. `rotate` is the page's /Rotate (0, 90, 180 or 270)."""
    content = b"".join(
        b"BT /F1 %d Tf %g %g Td (%s) Tj ET\n" % (font_size, x, y, text.encode("latin-1"))
        for text, x, y in words
    ) + b"".join(
        b"BT /F2 %d Tf %g %g Td (%s) Tj ET\n" % (font_size, x, y, text.encode("latin-1"))
        for text, x, y in symbol_words or []
    )
    return _assemble(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Rotate %d /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>" % (size[0], size[1], rotate),
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Symbol >>",
        ]
    )


def make_pinout_pdf() -> bytes:
    """Page 1 of a tiny 'datasheet': a pinout figure (pin numbers and names in the top-left
    quadrant, `VDD 10`, `CLK 6`, `GND 5`) and unrelated text in the bottom half."""
    return make_text_pdf(
        [
            ("VDD 10", 80, 700),
            ("CLK 6", 80, 670),
            ("GND 5", 80, 640),
            ("Ordering information", 80, 200),
        ]
    )


def make_quadrant_pdf(size: tuple[int, int] = (200, 200)) -> bytes:
    """A blank page with one solid red rectangle covering exactly its top-left quadrant."""
    width, height = size
    content = b"1 0 0 rg 0 %g %g %g re f" % (height / 2, width / 2, height / 2)
    return _assemble(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents 4 0 R >>"
            % (width, height),
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
        ]
    )
