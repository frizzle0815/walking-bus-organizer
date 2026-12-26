"""Track the order of participation and attendance changes per bus."""
from alembic import op
import sqlalchemy as sa

revision = 'ab41d96c0524'
down_revision = '51cd0402bced'
branch_labels = None
depends_on = None


def upgrade():
    for table in ('walking_bus', 'calendar_status'):
        op.add_column(table, sa.Column('revision', sa.BigInteger(), nullable=False, server_default='0'))


def downgrade():
    for table in ('calendar_status', 'walking_bus'):
        op.drop_column(table, 'revision')
