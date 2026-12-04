"""BlobStore on the local filesystem (a Docker volume in the compose stack)."""

from __future__ import annotations

import os
import secrets
import shutil
from pathlib import Path, PurePosixPath
from typing import BinaryIO


class InvalidBlobKeyError(ValueError):
    """The key is empty, absolute, contains `..`, or would resolve outside the root."""


class LocalBlobStore:
    """Stores each blob as a file under `root`.

    Keys are slash-separated relative paths such as `documents/<uuid>.pdf`. Writes go to a
    temporary file in the same folder and are moved into place with `os.replace`, so a
    reader never sees a half-written PDF.
    """

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def _resolve(self, key: str) -> Path:
        parts = PurePosixPath(key).parts
        if not key or "\\" in key or key.startswith("/") or ".." in parts or "\x00" in key:
            raise InvalidBlobKeyError(f"invalid blob key: {key!r}")
        target = (self._root / key).resolve()
        if not target.is_relative_to(self._root) or target == self._root:
            raise InvalidBlobKeyError(f"invalid blob key: {key!r}")
        return target

    def put(self, key: str, data: BinaryIO) -> None:
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
        try:
            with temp.open("xb") as out:
                shutil.copyfileobj(data, out)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp, target)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise

    def path(self, key: str) -> Path:
        return self._resolve(key)

    def delete(self, key: str) -> None:
        self._resolve(key).unlink(missing_ok=True)
