"""Drafts of rule / bracket-table changes and the stored bracket versions.

Approved rule versions go to the existing `rules` table (origin="workflow"); approved bracket tables to
`bracket_versions`. Both are read by the registry next to the files in rules_data/, so a new version is live
without a rebuild. Drafts are never evaluated by the engine.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, JSONType


def _now() -> datetime:
    return datetime.now(timezone.utc)


class RuleDraft(Base):
    __tablename__ = "rule_drafts"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # rule | brackets
    target_id: Mapped[str] = mapped_column(String(100), index=True)
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = a new rule / table
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    proposed_by: Mapped[str] = mapped_column(String(10))  # llm | copy | template
    payload: Mapped[dict] = mapped_column(JSONType)
    quotes: Mapped[list] = mapped_column(JSONType, default=list)  # [{field, quote}] from the proposer
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Bracket drafts: hand-computed reference cases (estimator_reference.json format) checked before approval.
    reference_cases: Mapped[list] = mapped_column(JSONType, default=list)
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)  # draft | approved | rejected
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"), nullable=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BracketVersion(Base):
    __tablename__ = "bracket_versions"
    __table_args__ = (UniqueConstraint("table_id", "version", name="uq_bracket_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    table_id: Mapped[str] = mapped_column(String(100), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(30))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    payload: Mapped[dict] = mapped_column(JSONType)
    origin: Mapped[str] = mapped_column(String(10), default="workflow")
    draft_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class WatchedDocument(Base):
    __tablename__ = "watched_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    url: Mapped[str] = mapped_column(String(600), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(10))  # pdf | news
    title: Mapped[str] = mapped_column(String(300))
    found_on: Mapped[str] = mapped_column(String(600))
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    draft_ids: Mapped[str | None] = mapped_column(String(400), nullable=True)  # comma-separated
    # new (imported, waiting for review) | changed (new version imported) | known (already in the corpus)
    # | skipped (not imported, e.g. limit reached) | failed
    status: Mapped[str] = mapped_column(String(10), index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    last_checked: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
