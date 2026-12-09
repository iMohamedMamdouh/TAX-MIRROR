"""staff_users, handoff_cases, answer_ratings (phase 8). No raw user text: questions are stored shielded.

Revision ID: 0005
Revises: 0004
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "staff_users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("display_name", sa.String(100), nullable=False, server_default=""),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(10), nullable=False, server_default="staff"),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("token_version", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("last_login_at", TS, nullable=True),
    )
    op.create_index("ix_staff_users_email", "staff_users", ["email"], unique=True)

    op.create_table(
        "handoff_cases",
        sa.Column("id", sa.String(16), primary_key=True),
        sa.Column("session_key", sa.String(64), nullable=False),
        sa.Column("language", sa.String(2), nullable=False, server_default="ar"),
        sa.Column("reason", sa.String(20), nullable=False),
        sa.Column("topics", JSONType, nullable=False),
        sa.Column("facts", JSONType, nullable=False),
        sa.Column("rules_checked", JSONType, nullable=False),
        sa.Column("question_redacted", sa.Text, nullable=True),
        sa.Column("redacted_types", JSONType, nullable=False),
        sa.Column("summary", sa.Text, nullable=False),
        sa.Column("summary_source", sa.String(10), nullable=False, server_default="template"),
        sa.Column("status", sa.String(20), nullable=False, server_default="new"),
        sa.Column("reply", sa.Text, nullable=True),
        sa.Column("staff_note", sa.Text, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("replied_at", TS, nullable=True),
        sa.Column("updated_by", sa.Integer, sa.ForeignKey("staff_users.id"), nullable=True),
    )
    for col in ("session_key", "reason", "status", "created_at"):
        op.create_index(f"ix_handoff_cases_{col}", "handoff_cases", [col])

    op.create_table(
        "answer_ratings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("staff_users.id"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("rating", sa.String(4), nullable=False),
        sa.Column("flagged", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("rule_ids", JSONType, nullable=False),
        sa.Column("handoff_id", sa.String(16), nullable=True),
        sa.Column("query_redacted", sa.Text, nullable=True),
        sa.Column("answer_snapshot", sa.Text, nullable=False),
        sa.Column("note", sa.Text, nullable=True),
        sa.Column("review_status", sa.String(10), nullable=False, server_default="open"),
        sa.Column("reviewer_note", sa.Text, nullable=True),
        sa.Column("reviewed_by", sa.Integer, sa.ForeignKey("staff_users.id"), nullable=True),
        sa.Column("reviewed_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False),
    )
    for col in ("user_id", "flagged", "review_status", "created_at"):
        op.create_index(f"ix_answer_ratings_{col}", "answer_ratings", [col])


def downgrade() -> None:
    op.drop_table("answer_ratings")
    op.drop_table("handoff_cases")
    op.drop_index("ix_staff_users_email", table_name="staff_users")
    op.drop_table("staff_users")
