"""Ingest official sources into the knowledge base.

    python -m app.knowledge.ingest              # every collected source in corpus/sources.json
    python -m app.knowledge.ingest --only LAW-6-2025 --force
    python -m app.knowledge.ingest --no-ocr     # skip scanned pages (fast)

Idempotent: a source is re-ingested only when its file hash, transcript or embedding model changed.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.knowledge.chunk import chunk_pages
from app.knowledge.embeddings import Embedder, get_embedder
from app.knowledge.extract import ExtractionError, extract_source, transcript_path
from app.knowledge.manifest import Manifest, SourceEntry, load_manifest, sha256_file
from app.knowledge.models import KnowledgeChunk, KnowledgeSource, _now
from app.knowledge.search import invalidate_index
from app.shield.normalize import normalize_for_search

log = logging.getLogger(__name__)


@dataclass
class IngestReport:
    ingested: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    chunks: int = 0

    def as_dict(self) -> dict:
        return {"ingested": self.ingested, "skipped": self.skipped, "failed": self.failed, "chunks": self.chunks}


def content_hash(corpus_dir: Path, entry: SourceEntry) -> str:
    """File hash, combined with the verified transcript when one exists."""
    h = hashlib.sha256(sha256_file(corpus_dir / entry.file).encode())
    tp = transcript_path(corpus_dir, entry.id)
    if tp.is_file():
        h.update(sha256_file(tp).encode())
    return h.hexdigest()


def ingest_source(db: Session, corpus_dir: Path, entry: SourceEntry, embedder: Embedder,
                  force: bool = False, allow_ocr: bool = True, dpi: int = 300) -> int | None:
    """Ingest one source. Returns the chunk count, or None when it was already up to date."""
    if not entry.is_available:
        raise ExtractionError(f"{entry.id} is not collected")
    digest = content_hash(corpus_dir, entry)
    existing = db.get(KnowledgeSource, entry.id)
    if (not force and existing is not None and existing.sha256 == digest
            and existing.embedding_model == embedder.name and existing.version == entry.version):
        return None

    pages = extract_source(corpus_dir, entry.id, entry.file, entry.text_layer, allow_ocr=allow_ocr, dpi=dpi)
    chunks = chunk_pages(pages)
    if not chunks:
        raise ExtractionError(f"{entry.id}: no text extracted")
    vectors = embedder.embed([c.text for c in chunks])

    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id == entry.id))
    src = existing or KnowledgeSource(source_id=entry.id)
    src.title = entry.title
    src.type = entry.type
    src.url = entry.url
    src.published_date = entry.published_date
    src.effective_date = entry.effective_date
    src.version = entry.version
    src.sha256 = digest
    src.embedding_model = embedder.name
    src.chunk_count = len(chunks)
    src.ocr_pages = sum(1 for p in pages if p.method == "ocr")
    src.ingested_at = _now()  # also marks the index as changed for every worker
    db.add(src)
    db.flush()
    for c, v in zip(chunks, vectors):
        db.add(KnowledgeChunk(
            source_id=entry.id, chunk_index=c.index, article=c.article, page_start=c.page_start,
            page_end=c.page_end, text=c.text, text_norm=normalize_for_search(c.text), extraction=c.method,
            numbers_reliable=c.numbers_reliable, embedding_model=embedder.name, embedding=[float(x) for x in v],
        ))
    db.commit()
    invalidate_index()
    return len(chunks)


def remove_stale_sources(db: Session, manifest: Manifest) -> list[str]:
    keep = {s.id for s in manifest.sources if s.is_available}
    stale = [sid for sid in db.scalars(select(KnowledgeSource.source_id)) if sid not in keep]
    for sid in stale:
        db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id == sid))
        db.execute(delete(KnowledgeSource).where(KnowledgeSource.source_id == sid))
    if stale:
        db.commit()
        invalidate_index()
    return stale


def ingest_all(db: Session, corpus_dir: Path, manifest: Manifest, embedder: Embedder, only: set[str] | None = None,
               force: bool = False, allow_ocr: bool = True, dpi: int = 300) -> IngestReport:
    report = IngestReport()
    for entry in manifest.sources:
        if only and entry.id not in only:
            continue
        if not entry.is_available or (not allow_ocr and entry.text_layer == "needs_ocr"
                                          and not transcript_path(corpus_dir, entry.id).is_file()):
            report.skipped.append(entry.id)
            continue
        try:
            n = ingest_source(db, corpus_dir, entry, embedder, force=force, allow_ocr=allow_ocr, dpi=dpi)
        except (ExtractionError, OSError) as exc:
            db.rollback()
            report.failed[entry.id] = str(exc)
            log.warning("ingest failed for %s: %s", entry.id, exc)
            continue
        if n is None:
            report.skipped.append(entry.id)
        else:
            report.ingested.append(entry.id)
            report.chunks += n
            log.info("ingested %s: %d chunks", entry.id, n)
    if not only:
        remove_stale_sources(db, manifest)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest corpus/sources.json into the knowledge base")
    parser.add_argument("--only", nargs="*", help="source ids to ingest")
    parser.add_argument("--force", action="store_true", help="re-ingest even if unchanged")
    parser.add_argument("--no-ocr", action="store_true", help="skip pages that need OCR")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    from app.core.db import SessionLocal

    settings = get_settings()
    manifest = load_manifest(settings.manifest_path)
    with SessionLocal() as db:
        report = ingest_all(db, settings.corpus_path, manifest, get_embedder(), only=set(args.only or []) or None,
                            force=args.force, allow_ocr=not args.no_ocr, dpi=settings.ocr_dpi)
    print(report.as_dict())
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
