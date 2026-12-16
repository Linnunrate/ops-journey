"""add host collection fields

Revision ID: d7c3b9aa2547
Revises: bc3e3580b957
"""

from alembic import op
import sqlalchemy as sa

revision = 'd7c3b9aa2547'
down_revision = 'bc3e3580b957'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('hosts', sa.Column('last_collected_at', sa.DateTime(), nullable=True))
    op.add_column('hosts', sa.Column('last_error', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('hosts', 'last_error')
    op.drop_column('hosts', 'last_collected_at')
