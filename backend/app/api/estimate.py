"""POST /api/estimate — guided, non-binding simplified-regime estimate.

The turnover is held in request memory only: not logged, not stored, not sent to the LLM. Invalid input
returns 422 with a fixed message that never echoes the value.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.answer.estimate import EstimateIn, handle_estimate
from app.answer.schema import Answer
from app.api.ask import build_deps, today
from app.core.db import get_db
from app.rules.brackets import select_table
from app.rules.estimator import TurnoverError
from app.rules.service import get_brackets
from app.tts.service import attach_speech

router = APIRouter(tags=["estimate"])

INVALID = {"code": "invalid_turnover",
           "message_ar": "أدخل حجم الأعمال السنوي رقمًا موجبًا بالجنيه (بحد أقصى رقمين عشريين).",
           "message_en": "Enter the annual turnover as a positive number in EGP (at most 2 decimals)."}


async def _parse(request: Request) -> EstimateIn:
    # Parsed by hand so FastAPI's validation errors (which echo the input) never carry the turnover.
    try:
        body = await request.json()
        return EstimateIn.model_validate(body)
    except Exception:  # noqa: BLE001
        raise HTTPException(422, INVALID) from None


@router.post("/estimate", response_model=Answer,
             openapi_extra={"requestBody": {"required": True, "content": {
                 "application/json": {"schema": EstimateIn.model_json_schema()}}}})
def estimate(req: EstimateIn = Depends(_parse), db: Session = Depends(get_db)) -> Answer:
    """Body: `{session_id?, annual_turnover, lang?, facts?}`. Only for the simplified regime. Returns the Answer
    contract with `estimate` filled when the rules engine finds the regime likely applies."""
    try:
        return attach_speech(handle_estimate(db, req, build_deps(db), as_of=today(), now=datetime.now(timezone.utc)))
    except TurnoverError:
        raise HTTPException(422, INVALID) from None


@router.get("/estimate/brackets")
def brackets(as_of: date | None = None) -> dict:
    """The bracket table in force (public data, no user input)."""
    t = select_table(get_brackets(), as_of or today())
    if t is None:
        return {"available": False}
    return {"available": True, "id": t.id, "version": t.version, "is_sample": t.is_sample,
            "effective_from": t.effective_from, "effective_to": t.effective_to, "method": t.method,
            "boundary": t.boundary, "ceiling_egp": str(t.regime_ceiling_egp), "source": t.source.model_dump(),
            "brackets": [{"from_egp": str(b.from_egp), "to_egp": str(b.to_egp), "rate_percent": str(b.rate_percent)}
                         for b in t.brackets]}
