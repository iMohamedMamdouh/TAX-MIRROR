"""Conversation session state and anonymized insight events. No user text is ever stored here."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, JSONType


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Categorical facts from facts.json only (ranges, never amounts or identifiers).
    facts: Mapped[dict] = mapped_column(JSONType, default=dict)
    asked_facts: Mapped[list] = mapped_column(JSONType, default=list)
    topics: Mapped[list] = mapped_column(JSONType, default=list)
    language: Mapped[str] = mapped_column(String(2), default="ar")
    turns: Mapped[int] = mapped_column(Integer, default=0)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class InsightEvent(Base):
    __tablename__ = "insight_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    intent: Mapped[str] = mapped_column(String(30), index=True)
    language: Mapped[str] = mapped_column(String(5))
    input_language: Mapped[str] = mapped_column(String(10))  # ar | franco | en
    status: Mapped[str] = mapped_column(String(30), index=True)
    gate: Mapped[str] = mapped_column(String(30))
    topics: Mapped[list] = mapped_column(JSONType, default=list)
    rule_ids: Mapped[list] = mapped_column(JSONType, default=list)
    redacted_types: Mapped[list] = mapped_column(JSONType, default=list)
    degraded: Mapped[bool] = mapped_column(Boolean, default=False)
    validator_fallback: Mapped[bool] = mapped_column(Boolean, default=False)
    understanding_source: Mapped[str] = mapped_column(String(20))
    retrieval_top_score: Mapped[int | None] = mapped_column(Integer, nullable=True)  # x1000
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    input_mode: Mapped[str] = mapped_column(String(10), default="text")  # text | voice | document | form
    # Final answers only: [[rule_id, condition_id, result], ...] — the "ambiguity radar" (no facts, no text).
    condition_results: Mapped[list] = mapped_column(JSONType, default=list)
    # {model: [calls, input_tokens, output_tokens, failed_calls]} for this request — cost tracking, no text.
    llm_usage: Mapped[dict] = mapped_column(JSONType, default=dict)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False, index=True)  # seed data, labelled in the UI
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
