"""dashboard: insight_events.condition_results / llm_usage / synthetic + question_samples (shielded, masked)

Revision ID: 0006
Revises: 0005
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.core.db import JSONType

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("insight_events", sa.Column("condition_results", JSONType, nullable=True))
    op.add_column("insight_events", sa.Column("llm_usage", JSONType, nullable=True))
    op.add_column("insight_events", sa.Column("synthetic", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_index("ix_insight_events_synthetic", "insight_events", ["synthetic"])
    op.create_table(
        "question_samples",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_id", sa.Integer(), sa.ForeignKey("insight_events.id", ondelete="CASCADE"), nullable=True),
        sa.Column("text_masked", sa.String(300), nullable=False),
        sa.Column("language", sa.String(5), nullable=False),
        sa.Column("intent", sa.String(30), nullable=False),
        sa.Column("gate", sa.String(30), nullable=False),
        sa.Column("topics", JSONType, nullable=True),
        sa.Column("synthetic", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_question_samples_gate", "question_samples", ["gate"])
    op.create_index("ix_question_samples_synthetic", "question_samples", ["synthetic"])
    op.create_index("ix_question_samples_created_at", "question_samples", ["created_at"])


def downgrade() -> None:
    op.drop_table("question_samples")
    op.drop_index("ix_insight_events_synthetic", "insight_events")
    with op.batch_alter_table("insight_events") as batch:
        batch.drop_column("synthetic")
        batch.drop_column("llm_usage")
        batch.drop_column("condition_results")
