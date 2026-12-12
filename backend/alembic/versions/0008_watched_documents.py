"""official-update watcher: watched_documents

Revision ID: 0008
Revises: 0007
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "watched_documents",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("url", sa.String(600), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("found_on", sa.String(600), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("source_id", sa.String(64), nullable=True),
        sa.Column("draft_ids", sa.String(400), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_checked", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_watched_documents_url", "watched_documents", ["url"], unique=True)
    op.create_index("ix_watched_documents_source_id", "watched_documents", ["source_id"])
    op.create_index("ix_watched_documents_status", "watched_documents", ["status"])
    op.create_index("ix_watched_documents_first_seen", "watched_documents", ["first_seen"])


def downgrade() -> None:
    op.drop_table("watched_documents")
