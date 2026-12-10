import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import ask, estimate, export, handoff, health, insights, knowledge, media, rules, staff, tts, updates
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.core.monitoring import init_sentry

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    _seed_admin()
    _use_rule_store()
    if settings.embedding_preload:
        # Load the embedding model once per worker, not on the first user request.
        from app.knowledge.embeddings import get_embedder

        try:
            get_embedder().embed_one("تهيئة")
        except Exception:  # noqa: BLE001 — search falls back to keyword-only; never block startup
            log.exception("embedding model failed to load; keyword search only")
    yield


def _use_rule_store() -> None:
    from app.core.db import SessionLocal
    from app.rules.service import set_rule_store

    set_rule_store(SessionLocal)


def _seed_admin() -> None:
    from app.core.db import SessionLocal
    from app.staff.auth import seed_admin

    try:
        with SessionLocal() as db:
            seed_admin(db)
    except Exception:  # noqa: BLE001 — e.g. migrations not applied yet; staff login simply has no admin
        log.exception("admin seed skipped")


def create_app() -> FastAPI:
    setup_logging()
    settings = get_settings()
    # Error monitoring only when SENTRY_DSN is set; personal data is scrubbed before anything is sent.
    init_sentry(settings.sentry_dsn, settings.app_env, settings.app_release)
    app = FastAPI(
        title="TAX MIRROR API",
        version="4.0.0",
        description="مرآة الضرائب الذكية — independent advisory prototype. Not an official ETA service.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(health.router, prefix="/api")
    app.include_router(rules.router, prefix="/api")
    app.include_router(rules.facts_router, prefix="/api")
    app.include_router(knowledge.router, prefix="/api")
    app.include_router(ask.router, prefix="/api")
    app.include_router(estimate.router, prefix="/api")
    app.include_router(media.router, prefix="/api")
    app.include_router(handoff.router, prefix="/api")
    app.include_router(staff.router, prefix="/api")
    app.include_router(insights.router, prefix="/api")
    app.include_router(updates.router, prefix="/api")
    app.include_router(export.router, prefix="/api")
    app.include_router(tts.router, prefix="/api")
    app.include_router(knowledge.admin_router)
    return app


app = create_app()
