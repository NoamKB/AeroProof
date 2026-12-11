"""Run lifecycle (M7): error codes on runs and run items, and the run item job statuses.

Only adds (the deploy migrates before restarting, next to the old version). The CHECK constraint
holds for every existing row: M5 wrote only `pending` and `queued`.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-11

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: Union[str, Sequence[str], None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("runs", sa.Column("error_code", sa.Text(), nullable=True))
    op.add_column("run_items", sa.Column("error_code", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_run_items_job_status"),
        "run_items",
        "job_status IN ('pending', 'queued', 'done', 'failed')",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("ck_run_items_job_status"), "run_items", type_="check")
    op.drop_column("run_items", "error_code")
    op.drop_column("runs", "error_code")
