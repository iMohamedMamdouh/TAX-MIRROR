"""POST /api/ask — the conversation endpoint."""

from __future__ import annotations

from datetime import date, datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.answer.orchestrator import AskIn, Deps, handle_ask
from app.answer.schema import Answer
from app.core.config import get_settings
from app.core.db import get_db
from app.knowledge.embeddings import get_embedder
from app.knowledge.manifest import cached_sources
from app.knowledge.search import get_index
from app.llm.factory import build_llm
from app.rules.service import get_brackets, get_facts, get_registry
from app.tts.service import attach_speech

router = APIRouter(tags=["ask"])


@lru_cache
def get_llm():
    return build_llm()


def build_deps(db: Session) -> Deps:
    s = get_settings()
    embedder = None
    index = None
    try:
        embedder = get_embedder()
        index = get_index(db, embedder.name)
    except Exception:  # noqa: BLE001 — retrieval is support; answering still works from the engine
        index = None
    return Deps(llm=get_llm(), embedder=embedder, index=index, registry=get_registry(), vocab=get_facts(), brackets=get_brackets(),
                min_retrieval_score=s.retrieval_min_score, retrieval_k=s.retrieval_k, sources=cached_sources(s.manifest_path))


def today() -> date:
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


@router.post("/ask", response_model=Answer, response_model_exclude_none=False)
def ask(req: AskIn, db: Session = Depends(get_db)) -> Answer:
    """Ask in Egyptian Arabic, Franco-Arabic or English. Text is shielded before anything else; no PII is
    stored or logged. Reply to a clarifying question with `answer: {fact, value}`."""
    if not req.text.strip() and req.answer is None:
        raise HTTPException(422, "text or answer is required")
    return attach_speech(handle_ask(db, req, build_deps(db), as_of=today(), now=datetime.now(timezone.utc)))
