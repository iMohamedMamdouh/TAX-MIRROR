"""Knowledge-base endpoints: search, list sources, and admin upload + ingest without restart."""

from __future__ import annotations

import hmac
from datetime import date

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.staff.auth import bearer, role_at_least, user_from_token
from app.core.db import get_db
from app.knowledge.embeddings import get_embedder
from app.knowledge.upload import UploadRejected, store_and_ingest
from app.knowledge.models import KnowledgeSource
from app.knowledge.search import SearchHit, get_index
from app.shield.redact import redact

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
admin_router = APIRouter(prefix="/admin", tags=["admin"])


class SearchOut(BaseModel):
    query_redacted: bool
    vector_search: bool
    hits: list[SearchHit]


class SourceOut(BaseModel):
    source_id: str
    title: str
    type: str
    url: str | None
    published_date: date | None
    effective_date: date | None
    version: int
    chunk_count: int
    ocr_pages: int


@router.get("/search", response_model=SearchOut)
def search(
    q: str = Query(..., min_length=2, max_length=500),
    k: int = Query(5, ge=1, le=20),
    source_id: list[str] | None = Query(None),
    db: Session = Depends(get_db),
) -> SearchOut:
    """Hybrid search over the official corpus. The query passes the PII shield first and is never stored."""
    clean, findings = redact(q)
    embedder = get_embedder()
    index = get_index(db, embedder.name)
    hits = index.search(clean, embedder, k=k, source_ids=set(source_id) if source_id else None)
    return SearchOut(query_redacted=bool(findings), vector_search=index.vectors is not None, hits=hits)


@router.get("/sources", response_model=list[SourceOut])
def sources(db: Session = Depends(get_db)) -> list[SourceOut]:
    rows = db.scalars(select(KnowledgeSource).order_by(KnowledgeSource.source_id))
    return [SourceOut.model_validate(r, from_attributes=True) for r in rows]


# ---------------------------------------------------------------- admin

def require_admin(x_admin_token: str | None = Header(None), authorization: str | None = Header(None),
                  db: Session = Depends(get_db)) -> str:
    """A staff JWT with the reviewer or admin role, or the ADMIN_API_TOKEN shared secret (scripts/CI)."""
    token = bearer(authorization)
    if token:
        user = user_from_token(db, token)
        if not role_at_least(user.role, "reviewer"):
            raise HTTPException(403, "insufficient role")
        return f"staff:{user.id}"
    expected = get_settings().admin_api_token
    if not expected:
        raise HTTPException(401, "staff login required")
    if not x_admin_token or not hmac.compare_digest(x_admin_token.encode(), expected.encode()):
        raise HTTPException(401, "invalid admin token")
    return "admin-token"


class CorpusUploadOut(BaseModel):
    source_id: str
    version: int
    sha256: str
    chunks: int
    ocr_pages: int



@admin_router.post("/corpus", response_model=CorpusUploadOut)
def upload_corpus(
    file: UploadFile = File(...),
    source_id: str = Form(...),
    title: str = Form(..., min_length=3, max_length=500),
    type: str = Form("law", max_length=40),
    url: str | None = Form(None, max_length=1000),
    published_date: date | None = Form(None),
    effective_date: date | None = Form(None),
    actor: str = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CorpusUploadOut:
    """Add or replace an official document and ingest it immediately (no restart)."""
    suffix = "." + (file.filename or "").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else ""
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = file.file.read(limit + 1)
    try:
        version, digest, n, ocr_pages = store_and_ingest(db, data, suffix, source_id, title, type, url,
                                                          published_date, effective_date, actor)
    except UploadRejected as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    return CorpusUploadOut(source_id=source_id, version=version, sha256=digest, chunks=n, ocr_pages=ocr_pages)
