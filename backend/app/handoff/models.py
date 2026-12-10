"""Handoff cases: what a staff member needs to answer a question the assistant could not, without PII.

Stored: categorical facts (facts.json values), rule results, the reason, a summary built from that
structured data, and the user's question AFTER shield.redact(). Never raw text, never an identifier.
The session id is kept only as a SHA-256 hash: it lets the same browser read the staff reply.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, JSONType
from app.staff import models as _staff_models  # noqa: F401  (staff_users must exist for the FK)

CASE_STATUSES = ("new", "answered", "needs_specialist", "content_gap")
REASONS = ("no_match", "needs_review", "user_request")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class HandoffCase(Base):
    __tablename__ = "handoff_cases"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    session_key: Mapped[str] = mapped_column(String(64), index=True)  # sha256(session_id)
    language: Mapped[str] = mapped_column(String(2), default="ar")
    reason: Mapped[str] = mapped_column(String(20), index=True)
    topics: Mapped[list] = mapped_column(JSONType, default=list)
    facts: Mapped[dict] = mapped_column(JSONType, default=dict)
    # [{rule_id, rule_version, title, status, conditions: [{id, label, result}], missing_facts}]
    rules_checked: Mapped[list] = mapped_column(JSONType, default=list)
    question_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    redacted_types: Mapped[list] = mapped_column(JSONType, default=list)
    summary: Mapped[str] = mapped_column(Text)
    summary_source: Mapped[str] = mapped_column(String(10), default="template")  # llm | template
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)
    reply: Mapped[str | None] = mapped_column(Text, nullable=True)  # shown to the user; shielded
    staff_note: Mapped[str | None] = mapped_column(Text, nullable=True)  # internal only; shielded
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"), nullable=True)
    # Set when an approved rule update touches a rule this item relied on (phase 10).
    stale_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stale_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
