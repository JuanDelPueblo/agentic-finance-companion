"""Record how much of each item's transaction history Plaid has delivered.

Existing items were synced long ago, so they start as complete. The next sync stores
Plaid's real status.

Revision ID: 0005
Revises: 8d6b4e5c91a2
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "8d6b4e5c91a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("plaid_items", sa.Column("history_status", sa.String(40), nullable=True))
    op.execute("UPDATE plaid_items SET history_status = 'HISTORICAL_UPDATE_COMPLETE'")


def downgrade() -> None:
    op.drop_column("plaid_items", "history_status")
