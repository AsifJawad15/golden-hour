"""how long temporary freezes really last, learned during a run

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Older runs have learned nothing, so they start empty."""
    op.add_column("runs", sa.Column("real_minutes", JSONB(), server_default="{}", nullable=False))


def downgrade() -> None:
    """Forgets what was learned. The cases still tell it in their steps."""
    op.drop_column("runs", "real_minutes")
