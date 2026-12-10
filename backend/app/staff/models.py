"""Staff accounts and answer ratings."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, JSONType

ROLES = ("staff", "reviewer", "admin")  # each role includes the ones before it
RATING_KINDS = ("search", "template", "handoff")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class StaffUser(Base):
    __tablename__ = "staff_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)  # stored lower-case
    display_name: Mapped[str] = mapped_column(String(100), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(10), default="staff")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Bumped on password change / deactivation: older tokens stop working.
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AnswerRating(Base):
    """A staff verdict on an assistant answer. Thumbs-down (or flagged) ratings form the reviewer queue."""

    __tablename__ = "answer_ratings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("staff_users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    rating: Mapped[str] = mapped_column(String(4))  # up | down
    flagged: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    rule_ids: Mapped[list] = mapped_column(JSONType, default=list)
    handoff_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    query_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_snapshot: Mapped[str] = mapped_column(Text)  # shielded copy of what was rated
    note: Mapped[str | None] = mapped_column(Text, nullable=True)  # shielded
    review_status: Mapped[str] = mapped_column(String(10), default="open", index=True)  # open | resolved
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    # Set when an approved rule update touches a rule this item relied on (phase 10).
    stale_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stale_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
