"""Dashboard (/api/staff/dashboard, any staff role) and operations/cost panel (/api/staff/ops, admin).

Built only from anonymized insight events and shielded, digit-masked question samples. No group smaller
than INSIGHT_MIN_GROUP is returned, and no member text is ever returned.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.ask import get_llm
from app.core.config import get_settings
from app.core.db import get_db
from app.insights.service import Dashboard, Ops, build_dashboard, build_ops, purge_old_samples
from app.knowledge.embeddings import Embedder, HashingEmbedder, get_embedder
from app.rules.service import get_registry
from app.staff.auth import require_role
from app.staff.models import StaffUser

log = logging.getLogger(__name__)
router = APIRouter(prefix="/staff", tags=["dashboard"])


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _embedder() -> Embedder:
    try:
        emb = get_embedder()
        emb.embed_one("تهيئة")
        return emb
    except Exception:  # noqa: BLE001 — the model is optional; grouping falls back to the hashing backend
        log.warning("embedding model unavailable; dashboard groups use the hashing backend")
        return HashingEmbedder()


def _topic_titles(lang: str) -> dict[str, str]:
    from app.answer.orchestrator import topic_infos

    infos, _ = topic_infos(get_registry(), utcnow().date())
    return {t.topic: (t.title_en if lang == "en" else t.title_ar) for t in infos}


@router.get("/dashboard", response_model=Dashboard)
def dashboard(days: int = Query(30, ge=1, le=365), include_synthetic: bool = True,
              lang: str = Query("ar", pattern="^(ar|en)$"),
              user: StaffUser = Depends(require_role("staff")), db: Session = Depends(get_db)) -> Dashboard:
    s = get_settings()
    now = utcnow()
    purge_old_samples(db, now, s.insight_sample_retention_days)
    return build_dashboard(db, now, days, include_synthetic, _embedder(), get_llm(), get_registry(),
                           _topic_titles(lang), min_group=s.insight_min_group,
                           cluster_threshold=s.insight_cluster_threshold, tz=s.timezone, lang=lang)


@router.get("/ops", response_model=Ops)
def ops(days: int = Query(30, ge=1, le=365), include_synthetic: bool = True,
        user: StaffUser = Depends(require_role("admin")), db: Session = Depends(get_db)) -> Ops:
    s = get_settings()
    return build_ops(db, utcnow(), days, include_synthetic, s.llm_prices, tz=s.timezone)
