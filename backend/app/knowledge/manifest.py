"""The official sources manifest (corpus/sources.json)."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

SourceStatus = Literal["to_collect", "collected", "reviewed"]
TextLayer = Literal["ok", "needs_ocr", "html"]

SOURCE_ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,63}$")


class SourceEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    title: str
    type: str
    url: str | None = None
    published_date: date | None = None
    # Effective date of the text, when the researcher has confirmed it. Never guessed.
    effective_date: date | None = None
    accessed_date: date | None = None
    version: int = 1
    file: str | None = None
    sha256: str | None = None
    text_layer: TextLayer | None = None
    status: SourceStatus = "to_collect"
    note: str | None = None

    @field_validator("id")
    @classmethod
    def _id_format(cls, v: str) -> str:
        if not SOURCE_ID_RE.match(v):
            raise ValueError(f"invalid source id {v!r}")
        return v

    @property
    def is_available(self) -> bool:
        return self.status in ("collected", "reviewed") and bool(self.file)


class Manifest(BaseModel):
    model_config = ConfigDict(extra="allow")

    version: int = 1
    note: str | None = None
    sources: list[SourceEntry]

    def get(self, source_id: str) -> SourceEntry | None:
        return next((s for s in self.sources if s.id == source_id), None)

    def upsert(self, entry: SourceEntry) -> None:
        for i, s in enumerate(self.sources):
            if s.id == entry.id:
                self.sources[i] = entry
                return
        self.sources.append(entry)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_manifest(path: Path) -> Manifest:
    return Manifest.model_validate(json.loads(path.read_text(encoding="utf-8")))


@lru_cache(maxsize=4)
def _sources_at(path: Path, _mtime_ns: int) -> list[SourceEntry]:
    return load_manifest(path).sources


def cached_sources(path: Path) -> list[SourceEntry]:
    """Manifest entries, re-read only when the file changes (uploads appear without a restart). [] if unreadable."""
    try:
        return _sources_at(path, path.stat().st_mtime_ns)
    except (OSError, ValueError):
        return []


def save_manifest(manifest: Manifest, path: Path) -> None:
    data = manifest.model_dump(mode="json", exclude_none=False)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
