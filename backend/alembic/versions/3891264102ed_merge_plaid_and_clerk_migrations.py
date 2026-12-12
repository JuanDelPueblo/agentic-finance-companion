"""Merge Plaid and Clerk migrations

Revision ID: 3891264102ed
Revises: 0005, 665e80099d2c
Create Date: 2026-12-12 19:23:13.245881

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3891264102ed'
down_revision: Union[str, Sequence[str], None] = ('0005', '665e80099d2c')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
