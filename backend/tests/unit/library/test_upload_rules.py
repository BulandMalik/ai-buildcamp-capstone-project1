from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from procurement_app.library.domain.models import Document
from procurement_app.library.domain.upload import (
    FileTooLargeError,
    NotAPdfError,
    UploadRejectedError,
    check_pdf_bytes,
    display_filename,
)

MB = 1024 * 1024


def test_valid_pdf_bytes_pass() -> None:
    check_pdf_bytes(b"%PDF-1.7 body", max_bytes=MB)


@pytest.mark.parametrize("data", [b"", b"hello world", b"  %PDF-1.7", b"PK\x03\x04"])
def test_non_pdf_is_rejected(data: bytes) -> None:
    with pytest.raises(NotAPdfError):
        check_pdf_bytes(data, max_bytes=MB)


def test_oversize_is_rejected_before_magic_check() -> None:
    with pytest.raises(FileTooLargeError, match="1 MB"):
        check_pdf_bytes(b"not a pdf" + b"x" * MB, max_bytes=MB)


def test_all_rejections_share_a_base_class() -> None:
    assert issubclass(NotAPdfError, UploadRejectedError)
    assert issubclass(FileTooLargeError, UploadRejectedError)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("sit7101.pdf", "sit7101.pdf"),
        ("../../etc/x.pdf", "x.pdf"),
        ("C:\\Users\\me\\ds.pdf", "ds.pdf"),
        ("/abs/path/ds.pdf", "ds.pdf"),
        ("a\x00b\x1f\n.pdf", "ab.pdf"),
        ("  spaced name.pdf  ", "spaced name.pdf"),
        ("", "upload.pdf"),
        ("   ", "upload.pdf"),
        (None, "upload.pdf"),
        ("..", "upload.pdf"),
        ("dir/", "upload.pdf"),
    ],
)
def test_display_filename_is_a_safe_basename(raw: str | None, expected: str) -> None:
    assert display_filename(raw) == expected


def test_display_filename_caps_length() -> None:
    assert len(display_filename("a" * 400 + ".pdf")) == 255


def test_register_carries_upload_tid_and_page_count() -> None:
    tid = "a" * 32
    doc = Document.register(
        uuid4(), "x.pdf", "b" * 64, datetime.now(UTC), created_app_tid=tid, page_count=7
    )
    assert doc.created_app_tid == tid and doc.page_count == 7
    # Fields survive the lifecycle.
    assert doc.start_parsing().start_indexing(7).mark_ready().created_app_tid == tid


@pytest.mark.parametrize(("tid", "pages"), [("nothex", None), ("A" * 32, None), (None, 0)])
def test_register_rejects_bad_optional_fields(tid: str | None, pages: int | None) -> None:
    with pytest.raises(ValueError):
        Document.register(
            uuid4(), "x.pdf", "b" * 64, datetime.now(UTC), created_app_tid=tid, page_count=pages
        )
