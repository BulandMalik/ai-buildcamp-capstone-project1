"""Tiny PDFs generated in code for tests. Never use the (private) datasheet fixtures."""

from __future__ import annotations

import hashlib
import io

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
