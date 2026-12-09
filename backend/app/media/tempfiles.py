"""Ephemeral files for uploads that a tool can only read from disk (PDFs for poppler, audio for ffprobe /
local Whisper). Each file lives in a private 0700 directory, is written 0600, and is deleted when the
`with` block ends, also on errors. Nothing is kept after a request."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.core.config import get_settings


def media_root() -> Path:
    base = get_settings().media_tmp_dir or tempfile.gettempdir()
    root = Path(base) / "tax-mirror-media"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


@contextmanager
def ephemeral_dir() -> Iterator[Path]:
    d = Path(tempfile.mkdtemp(prefix="req-", dir=media_root()))
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


@contextmanager
def ephemeral_file(data: bytes, suffix: str) -> Iterator[Path]:
    with ephemeral_dir() as d:
        path = d / f"upload{suffix}"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        yield path
