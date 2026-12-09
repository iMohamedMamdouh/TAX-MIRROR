"""Public handoff endpoints: ask for a staff member, and read the staff reply.

No contact data is ever collected. The reply is read back by the same browser with its session id
(stored server-side only as a SHA-256 hash), so a case id alone reveals nothing.
"""

from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.answer.models import ChatSession
from app.answer.session import SESSION_TTL, _aware
from app.api.ask import get_llm, today
from app.core.config import get_settings
from app.core.db import get_db
from app.core.ratelimit import RateLimiter, client_key
from app.handoff.models import HandoffCase
from app.handoff.service import CaseInput, create_case, rules_checked, session_key, shield_question
from app.rules.evaluator import OverallStatus
from app.rules.service import get_facts, get_registry

router = APIRouter(prefix="/handoff", tags=["handoff"])
_limiter = RateLimiter(limit=5)
DEDUPE_WINDOW = timedelta(hours=2)


class HandoffIn(BaseModel):
    session_id: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    # The question to forward (optional). It is shielded before anything else, like every user text.
    question: str | None = Field(None, max_length=2000)
    lang: str | None = Field(None, pattern="^(ar|en)$")


class HandoffOut(BaseModel):
    handoff_id: str
    status: str
    reply: str | None = None
    replied_at: datetime | None = None
    created_at: datetime


def _limit(request: Request) -> None:
    _limiter.limit = get_settings().handoff_rate_limit_per_minute
    if not _limiter.allow(client_key(request)):
        raise HTTPException(429, {"code": "rate_limited", "message_ar": "طلبات كثيرة، حاول بعد دقيقة.",
                                  "message_en": "Too many requests, try again in a minute."},
                            headers={"Retry-After": "60"})


def _out(c: HandoffCase) -> HandoffOut:
    return HandoffOut(handoff_id=c.id, status=c.status, reply=c.reply if c.status == "answered" else None,
                      replied_at=c.replied_at if c.status == "answered" else None, created_at=c.created_at)


@router.post("", response_model=HandoffOut, dependencies=[Depends(_limit)])
def request_handoff(req: HandoffIn, db: Session = Depends(get_db)) -> HandoffOut:
    """Forward the current conversation to a staff member: categorical facts, engine results and the
    shielded question only. Asking twice within the same conversation returns the open case."""
    now = datetime.now(timezone.utc)
    session = db.get(ChatSession, req.session_id)
    if session is None or now - _aware(session.updated_at) > SESSION_TTL:
        raise HTTPException(404, {"code": "session_expired", "message_ar": "انتهت المحادثة؛ ابدأ سؤالك من جديد.",
                                  "message_en": "This conversation expired; please ask again."})
    key = session_key(session.id)
    open_case = db.scalar(select(HandoffCase).where(
        HandoffCase.session_key == key, HandoffCase.status == "new",
        HandoffCase.created_at >= now - DEDUPE_WINDOW).order_by(HandoffCase.created_at.desc()))
    if open_case is not None:
        return _out(open_case)
    question, types = shield_question(req.question)
    registry, vocab, as_of = get_registry(), get_facts(), today()
    facts, topics = dict(session.facts or {}), list(session.topics or [])
    evals = rules_checked(registry, topics, facts, as_of)
    reason = "needs_review" if any(e.status is OverallStatus.needs_review for e in evals) else "user_request"
    lang = req.lang or session.language or "ar"
    case = create_case(db, session, CaseInput(reason=reason, language="en" if lang == "en" else "ar",
                                              topics=topics, facts=facts, question_redacted=question,
                                              redacted_types=types),
                       registry, vocab, get_llm(), as_of, now)
    return _out(case)


@router.get("/{handoff_id}", response_model=HandoffOut)
def read_handoff(handoff_id: str, session_id: str, db: Session = Depends(get_db)) -> HandoffOut:
    """Status and staff reply, for the conversation that created the case only."""
    case = db.get(HandoffCase, handoff_id[:16])
    if case is None or not hmac.compare_digest(case.session_key, session_key(session_id[:64])):
        raise HTTPException(404, "not found")
    return _out(case)
