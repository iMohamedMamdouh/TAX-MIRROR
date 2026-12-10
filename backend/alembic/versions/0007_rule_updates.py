"""rule updates: rule_drafts, bracket_versions, rules.origin/draft_id/approved_by, stale marks

Revision ID: 0007
Revises: 0006
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.core.db import JSONType

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("rules", sa.Column("origin", sa.String(10), nullable=False, server_default="file"))
    op.add_column("rules", sa.Column("draft_id", sa.String(16), nullable=True))
    op.add_column("rules", sa.Column("approved_by", sa.Integer(), nullable=True))
    op.create_index("ix_rules_origin", "rules", ["origin"])
    for table in ("handoff_cases", "answer_ratings"):
        op.add_column(table, sa.Column("stale_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("stale_reason", sa.String(200), nullable=True))
    op.create_table(
        "rule_drafts",
        sa.Column("id", sa.String(16), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("target_id", sa.String(100), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=True),
        sa.Column("source_id", sa.String(64), nullable=True),
        sa.Column("proposed_by", sa.String(10), nullable=False),
        sa.Column("payload", JSONType, nullable=False),
        sa.Column("quotes", JSONType, nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("reference_cases", JSONType, nullable=True),
        sa.Column("status", sa.String(12), nullable=False, server_default="draft"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("published_version", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("staff_users.id"), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("staff_users.id"), nullable=True),
        sa.Column("approved_by", sa.Integer(), sa.ForeignKey("staff_users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_rule_drafts_target_id", "rule_drafts", ["target_id"])
    op.create_index("ix_rule_drafts_source_id", "rule_drafts", ["source_id"])
    op.create_index("ix_rule_drafts_status", "rule_drafts", ["status"])
    op.create_index("ix_rule_drafts_created_at", "rule_drafts", ["created_at"])
    op.create_table(
        "bracket_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("table_id", sa.String(100), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("payload", JSONType, nullable=False),
        sa.Column("origin", sa.String(10), nullable=False, server_default="workflow"),
        sa.Column("draft_id", sa.String(16), nullable=True),
        sa.Column("approved_by", sa.Integer(), sa.ForeignKey("staff_users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("table_id", "version", name="uq_bracket_version"),
    )
    op.create_index("ix_bracket_versions_table_id", "bracket_versions", ["table_id"])


def downgrade() -> None:
    op.drop_table("bracket_versions")
    op.drop_table("rule_drafts")
    for table in ("answer_ratings", "handoff_cases"):
        with op.batch_alter_table(table) as b:
            b.drop_column("stale_reason")
            b.drop_column("stale_at")
    op.drop_index("ix_rules_origin", table_name="rules")
    with op.batch_alter_table("rules") as b:
        b.drop_column("approved_by")
        b.drop_column("draft_id")
        b.drop_column("origin")
