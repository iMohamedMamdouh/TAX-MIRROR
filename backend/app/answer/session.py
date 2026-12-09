"""Per-conversation fact memory: categorical facts merged turn by turn, expiring after 2 hours."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.answer.models import ChatSession

SESSION_TTL = timedelta(hours=2)
_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def load_session(db: Session, session_id: str | None, now: datetime) -> ChatSession:
    """Return the live session, or a fresh one. Unknown/expired/malformed ids start a new session."""
    if session_id and _SESSION_ID.match(session_id):
        s = db.get(ChatSession, session_id)
        if s is not None and now - _aware(s.updated_at) <= SESSION_TTL:
            return s
        if s is not None:
            db.delete(s)
            db.flush()
    new_id = session_id if (session_id and _SESSION_ID.match(session_id)) else uuid.uuid4().hex
    s = ChatSession(id=new_id, facts={}, asked_facts=[], topics=[], turns=0, failures=0, created_at=now,
                    updated_at=now)
    db.add(s)
    return s


def merge_facts(current: dict, new: dict) -> dict:
    """New, concrete values win; an explicit 'unknown' never erases a known value."""
    merged = dict(current)
    for k, v in new.items():
        if v == "unknown" and merged.get(k) not in (None, "unknown"):
            continue
        merged[k] = v
    return merged


def purge_expired(db: Session, now: datetime) -> int:
    res = db.execute(delete(ChatSession).where(ChatSession.updated_at < now - SESSION_TTL))
    db.commit()
    return res.rowcount or 0
