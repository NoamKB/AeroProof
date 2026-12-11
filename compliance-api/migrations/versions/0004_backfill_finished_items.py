"""Backfill (M8): run items assessed before M7 are done, and their finished runs completed.

Before M7 a stored finding did not change its run item's job status, so items assessed then are
still `queued` and their runs `running` (shown as "Assessing, 0 of N" in the UI, no export). The
same rule the API applies since M7 (runs.refresh_run_status): an item with a finding is done; a
running run with no unfinished included item is completed. Data only, safe to run again.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-11

"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        UPDATE run_items SET job_status = 'done', error_code = NULL
        WHERE job_status IN ('pending', 'queued')
          AND id IN (SELECT run_item_id FROM findings)
        """
    )
    op.execute(
        """
        UPDATE runs SET status = 'completed'
        WHERE status = 'running'
          AND NOT EXISTS (
            SELECT 1 FROM run_items
            WHERE run_items.run_id = runs.id
              AND run_items.included
              AND run_items.job_status IN ('pending', 'queued')
          )
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Nothing to undo: the backfilled values are valid under 0003 too
