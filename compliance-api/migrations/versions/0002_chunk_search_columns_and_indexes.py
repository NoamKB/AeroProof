"""Chunk search columns and indexes (M3): seq, paths, context; HNSW, GIN and order indexes.

Generated with `alembic revision --autogenerate`, then reviewed. Only adds (the deploy migrates
before restarting, next to the old version). The NOT NULL columns are safe without a default:
no code wrote chunks before M3, so the table is empty everywhere.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09 13:12:22.184882

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("chunks", sa.Column("seq", sa.Integer(), nullable=False))
    op.add_column("chunks", sa.Column("paths", postgresql.ARRAY(sa.Text()), nullable=False))
    op.add_column("chunks", sa.Column("context", sa.Text(), nullable=False))
    op.create_index("ix_chunks_document_id_seq", "chunks", ["document_id", "seq"], unique=False)
    op.create_index(
        "ix_chunks_embedding",
        "chunks",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index("ix_chunks_paths", "chunks", ["paths"], unique=False, postgresql_using="gin")
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], unique=False, postgresql_using="gin")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_chunks_tsv", table_name="chunks", postgresql_using="gin")
    op.drop_index("ix_chunks_paths", table_name="chunks", postgresql_using="gin")
    op.drop_index(
        "ix_chunks_embedding",
        table_name="chunks",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.drop_index("ix_chunks_document_id_seq", table_name="chunks")
    op.drop_column("chunks", "context")
    op.drop_column("chunks", "paths")
    op.drop_column("chunks", "seq")
