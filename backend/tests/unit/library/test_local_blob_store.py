from __future__ import annotations

import io
from pathlib import Path

import pytest

from procurement_app.library.adapters.outbound.local.blob_store import (
    InvalidBlobKeyError,
    LocalBlobStore,
)

KEY = "documents/3f2a.pdf"


def test_put_then_path_returns_the_bytes(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    store.put(KEY, io.BytesIO(b"%PDF-1.7"))
    assert store.path(KEY) == tmp_path.resolve() / KEY
    assert store.path(KEY).read_bytes() == b"%PDF-1.7"


def test_put_overwrites_atomically_and_leaves_no_temp_files(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    store.put(KEY, io.BytesIO(b"one"))
    store.put(KEY, io.BytesIO(b"two"))
    assert store.path(KEY).read_bytes() == b"two"
    assert [p.name for p in store.path(KEY).parent.iterdir()] == ["3f2a.pdf"]


def test_failed_write_leaves_neither_file_nor_temp(tmp_path: Path) -> None:
    class Exploding(io.RawIOBase):
        def readable(self) -> bool:
            return True

        def readinto(self, buffer: object) -> int:
            raise OSError("disk read error")

    store = LocalBlobStore(tmp_path)
    with pytest.raises(OSError, match="disk read error"):
        store.put(KEY, io.BufferedReader(Exploding()))
    assert list((tmp_path / "documents").iterdir()) == []


def test_delete_removes_the_file_and_missing_key_is_a_noop(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    store.put(KEY, io.BytesIO(b"x"))
    store.delete(KEY)
    assert not store.path(KEY).exists()
    store.delete(KEY)  # no error
    store.delete("documents/never-existed.pdf")


@pytest.mark.parametrize(
    "key",
    [
        "",
        "/etc/passwd",
        "../outside.pdf",
        "documents/../../outside.pdf",
        "documents/..",
        "..\\outside.pdf",
        "a\x00b.pdf",
        ".",
        "documents/../",
    ],
)
def test_keys_that_escape_the_root_are_rejected(tmp_path: Path, key: str) -> None:
    store = LocalBlobStore(tmp_path / "blobs")
    for call in (
        lambda: store.put(key, io.BytesIO(b"x")),
        lambda: store.path(key),
        lambda: store.delete(key),
    ):
        with pytest.raises(InvalidBlobKeyError):
            call()
    assert not (tmp_path / "outside.pdf").exists()


def test_symlink_escaping_the_root_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "blobs"
    (root / "documents").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "evil").symlink_to(outside, target_is_directory=True)
    with pytest.raises(InvalidBlobKeyError):
        LocalBlobStore(root).put("evil/x.pdf", io.BytesIO(b"x"))
    assert list(outside.iterdir()) == []
