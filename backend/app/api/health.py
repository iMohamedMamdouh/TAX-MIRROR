"""Uptime endpoints (UptimeRobot-compatible: plain 200 / 503, GET or HEAD, no auth, no personal data).

/health  — liveness: the process answers. Never touches the database.
/ready   — readiness: the database answers and the rules registry is loaded. 503 otherwise.
"""

import logging

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import text

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)


class HealthOut(BaseModel):
    status: str
    service: str = "tax-mirror"


class ReadyOut(BaseModel):
    status: str  # ready | not_ready
    service: str = "tax-mirror"
    checks: dict[str, str]


@router.api_route("/health", methods=["GET", "HEAD"], response_model=HealthOut)
def health() -> HealthOut:
    return HealthOut(status="ok")


def _check_db() -> str:
    from app.core.db import SessionLocal

    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return "ok"
    except Exception:  # noqa: BLE001 — report, never raise from a probe
        log.warning("readiness: database unavailable")
        return "fail"


def _check_rules() -> str:
    from app.rules.service import get_registry

    try:
        registry = get_registry()
        return "ok" if len(registry.rules) > 0 else "empty"
    except Exception:  # noqa: BLE001
        log.warning("readiness: rules registry failed to load")
        return "fail"


@router.api_route("/ready", methods=["GET", "HEAD"], response_model=ReadyOut,
                  responses={503: {"model": ReadyOut}})
def ready(response: Response) -> ReadyOut:
    checks = {"database": _check_db(), "rules": _check_rules()}
    ok = all(v == "ok" for v in checks.values())
    if not ok:
        response.status_code = 503
    response.headers["Cache-Control"] = "no-store"
    return ReadyOut(status="ready" if ok else "not_ready", checks=checks)
