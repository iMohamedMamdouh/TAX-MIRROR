"""conversation sessions (categorical facts only) and anonymized insight events

Revision ID: 0003
Revises: 0002
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "chat_sessions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("facts", JSON, nullable=False),
        sa.Column("asked_facts", JSON, nullable=False),
        sa.Column("topics", JSON, nullable=False),
        sa.Column("language", sa.String(2), nullable=False),
        sa.Column("turns", sa.Integer(), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_chat_sessions_updated_at", "chat_sessions", ["updated_at"])
    op.create_table(
        "insight_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("intent", sa.String(30), nullable=False),
        sa.Column("language", sa.String(5), nullable=False),
        sa.Column("input_language", sa.String(10), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("gate", sa.String(30), nullable=False),
        sa.Column("topics", JSON, nullable=False),
        sa.Column("rule_ids", JSON, nullable=False),
        sa.Column("redacted_types", JSON, nullable=False),
        sa.Column("degraded", sa.Boolean(), nullable=False),
        sa.Column("validator_fallback", sa.Boolean(), nullable=False),
        sa.Column("understanding_source", sa.String(20), nullable=False),
        sa.Column("retrieval_top_score", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_insight_events_intent", "insight_events", ["intent"])
    op.create_index("ix_insight_events_status", "insight_events", ["status"])
    op.create_index("ix_insight_events_created_at", "insight_events", ["created_at"])


def downgrade() -> None:
    op.drop_table("insight_events")
    op.drop_table("chat_sessions")
