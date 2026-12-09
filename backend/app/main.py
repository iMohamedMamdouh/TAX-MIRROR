from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import health, rules
from app.core.config import get_settings
from app.core.logging import setup_logging


def create_app() -> FastAPI:
    setup_logging()
    settings = get_settings()
    app = FastAPI(
        title="TAX MIRROR API",
        version="4.0.0",
        description="مرآة الضرائب الذكية — independent advisory prototype. Not an official ETA service.",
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
    return app


app = create_app()
