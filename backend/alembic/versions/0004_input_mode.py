"""insight_events.input_mode (text | voice | document | form) — counts only, no content

Revision ID: 0004
Revises: 0003
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("insight_events", sa.Column("input_mode", sa.String(10), nullable=False, server_default="text"))


def downgrade() -> None:
    with op.batch_alter_table("insight_events") as batch:
        batch.drop_column("input_mode")
