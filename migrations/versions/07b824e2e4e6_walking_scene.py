"""Wetter zur Fahrt und einmalige Stationsankunft je Tag."""

from alembic import op
import sqlalchemy as sa

revision = '07b824e2e4e6'
down_revision = 'ca64b07d03db'
branch_labels = None
depends_on = None


def upgrade():
    for table in ('weather', 'weather_calculation'):
        op.add_column(table, sa.Column('temperature_c', sa.Float(), nullable=True))
        op.add_column(table, sa.Column('wind_kmh', sa.Float(), nullable=True))
    op.add_column('station', sa.Column('last_completed_on', sa.Date(), nullable=True))


def downgrade():
    op.drop_column('station', 'last_completed_on')
    for table in ('weather_calculation', 'weather'):
        op.drop_column(table, 'wind_kmh')
        op.drop_column(table, 'temperature_c')
