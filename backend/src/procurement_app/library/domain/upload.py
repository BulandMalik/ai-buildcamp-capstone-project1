"""Upload rules: pure functions and the errors that reject an upload (no I/O).

Every rejection is an `UploadRejectedError`, so the HTTP adapter maps one family of
exceptions to 400/413 and the use case counts them with one KPI label (`error_type`).
"""

from __future__ import annotations

PDF_MAGIC = b"%PDF-"
DEFAULT_FILENAME = "upload.pdf"
MAX_FILENAME_LENGTH = 255


class UploadRejectedError(ValueError):
    """The file may not be stored. The message is safe to show to the user."""


class NotAPdfError(UploadRejectedError):
    pass


class FileTooLargeError(UploadRejectedError):
    pass


class EncryptedPdfError(UploadRejectedError):
    pass


class TooManyPagesError(UploadRejectedError):
    pass


class CorruptPdfError(UploadRejectedError):
    pass


def check_pdf_bytes(data: bytes, max_bytes: int) -> None:
    """Reject empty, over-size and non-PDF content, checking the size first.

    Only looks at the length and the `%PDF-` magic bytes; whether the file really parses
    is the inspector's job.
    """
    if len(data) > max_bytes:
        raise FileTooLargeError(f"file is larger than the {max_bytes // (1024 * 1024)} MB limit")
    if not data:
        raise NotAPdfError("the file is empty")
    if not data.startswith(PDF_MAGIC):
        raise NotAPdfError("the file is not a PDF (missing %PDF- header)")


def display_filename(name: str | None) -> str:
    """A safe name to show in the UI, never used as a path.

    Keeps only the last path component (both `/` and `\\` separate components), drops
    control characters, and caps the length. Falls back to `upload.pdf`.
    """
    last = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in last if ch.isprintable()).strip()
    if cleaned in {"", ".", ".."}:
        return DEFAULT_FILENAME
    return cleaned[:MAX_FILENAME_LENGTH]
