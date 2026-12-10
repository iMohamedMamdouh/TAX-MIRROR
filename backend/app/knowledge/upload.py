"""Store an official document in the corpus (file + manifest entry) and ingest it at once — no restart.

Shared by POST /admin/corpus and the rule-update import (phase 10)."""

from __future__ import annotations

import threading
from datetime import date

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.knowledge.embeddings import get_embedder
from app.knowledge.extract import ExtractionError
from app.knowledge.ingest import ingest_source
from app.knowledge.manifest import SOURCE_ID_RE, SourceEntry, load_manifest, save_manifest, sha256_file
from app.knowledge.models import KnowledgeSource
from app.rules.models import AuditLog

ALLOWED = {".pdf": b"%PDF-", ".html": None, ".htm": None, ".txt": None}
_manifest_lock = threading.Lock()


class UploadRejected(ValueError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def store_and_ingest(db: Session, data: bytes, suffix: str, source_id: str, title: str, type: str,
                     url: str | None, published_date: date | None, effective_date: date | None,
                     actor: str) -> tuple[int, str, int, int]:
    """Returns (version, sha256, chunks, ocr_pages). Raises UploadRejected for bad input."""
    settings = get_settings()
    if not SOURCE_ID_RE.match(source_id):
        raise UploadRejected(422, "source_id must be upper-case letters, digits and dashes (e.g. LAW-6-2025)")
    if suffix not in ALLOWED:
        raise UploadRejected(415, "only PDF, HTML or TXT files are accepted")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise UploadRejected(413, f"file larger than {settings.max_upload_mb} MB")
    if not data.strip():
        raise UploadRejected(422, "empty document")
    magic = ALLOWED[suffix]
    if magic and not data.startswith(magic):
        raise UploadRejected(415, "file content does not match its extension")

    corpus = settings.corpus_path
    rel = f"{'web/' if suffix in ('.html', '.htm') else ''}{source_id}{suffix}"
    target = corpus / rel
    target.parent.mkdir(parents=True, exist_ok=True)

    with _manifest_lock:
        manifest = load_manifest(settings.manifest_path)
        old = manifest.get(source_id)
        tmp = target.with_suffix(target.suffix + ".upload")
        tmp.write_bytes(data)
        digest = sha256_file(tmp)
        changed = old is None or old.sha256 != digest
        version = (old.version + 1) if (old and old.is_available and changed) else (old.version if old else 1)
        tmp.replace(target)
        entry = SourceEntry(
            **{**(old.model_dump() if old else {}),
               "id": source_id, "title": title, "type": type, "url": url or (old.url if old else None),
               "published_date": published_date, "effective_date": effective_date,
               "accessed_date": date.today(), "version": version, "file": rel, "sha256": digest,
               "text_layer": "html" if suffix in (".html", ".htm") else None, "status": "collected"},
        )
        manifest.upsert(entry)
        save_manifest(manifest, settings.manifest_path)

    try:
        n = ingest_source(db, corpus, entry, get_embedder(), force=True, dpi=settings.ocr_dpi)
    except ExtractionError as exc:
        raise UploadRejected(422, f"could not extract text: {exc}") from exc
    src = db.get(KnowledgeSource, source_id)
    db.add(AuditLog(actor=actor, action="corpus_upload", entity_type="knowledge_source", entity_id=source_id,
                    details={"version": version, "sha256": digest, "chunks": n}))
    db.commit()
    return version, digest, n or 0, src.ocr_pages if src else 0
