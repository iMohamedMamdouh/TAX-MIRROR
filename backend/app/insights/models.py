"""Shielded question samples for clustering the most frequent and the uncovered questions.

The text was redacted by shield.redact() before it got here and digits are masked as well, so no amount or
identifier is kept. Samples are never shown in the dashboard: only a paraphrase or aggregate keywords of a
group of at least INSIGHT_MIN_GROUP samples. Deleted after INSIGHT_SAMPLE_RETENTION_DAYS.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, JSONType
from app.shield.normalize import to_ascii_digits

MAX_SAMPLE_CHARS = 300
_DIGITS = re.compile(r"\d+(?:[.,٫٬]\d+)*")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def mask_sample(shielded_text: str) -> str:
    """Shielded text → stored sample: digits masked, whitespace collapsed, length capped."""
    text = _DIGITS.sub("#", to_ascii_digits(shielded_text or ""))
    return " ".join(text.split())[:MAX_SAMPLE_CHARS]


class QuestionSample(Base):
    __tablename__ = "question_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("insight_events.id", ondelete="CASCADE"), nullable=True)
    text_masked: Mapped[str] = mapped_column(String(MAX_SAMPLE_CHARS))
    language: Mapped[str] = mapped_column(String(5))
    intent: Mapped[str] = mapped_column(String(30))
    gate: Mapped[str] = mapped_column(String(30), index=True)
    topics: Mapped[list] = mapped_column(JSONType, default=list)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
