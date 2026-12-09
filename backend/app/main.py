import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import ask, estimate, health, knowledge, media, rules
from app.core.config import get_settings
from app.core.logging import setup_logging

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    if settings.embedding_preload:
        # Load the embedding model once per worker, not on the first user request.
        from app.knowledge.embeddings import get_embedder

        try:
            get_embedder().embed_one("تهيئة")
        except Exception:  # noqa: BLE001 — search falls back to keyword-only; never block startup
            log.exception("embedding model failed to load; keyword search only")
    yield


def create_app() -> FastAPI:
    setup_logging()
    settings = get_settings()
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
    app.include_router(knowledge.admin_router)
    return app


app = create_app()
