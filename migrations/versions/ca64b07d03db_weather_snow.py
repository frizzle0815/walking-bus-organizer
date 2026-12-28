"""Schneeanteil am Niederschlag als Wasseräquivalent speichern."""

from alembic import op
import sqlalchemy as sa

revision = 'ca64b07d03db'
down_revision = 'af230ecb845b'
branch_labels = None
depends_on = None


def upgrade():
    for table in ('weather', 'weather_calculation'):
        op.add_column(table, sa.Column('snow', sa.Float(), nullable=True))


def downgrade():
    for table in ('weather_calculation', 'weather'):
        op.drop_column(table, 'snow')
