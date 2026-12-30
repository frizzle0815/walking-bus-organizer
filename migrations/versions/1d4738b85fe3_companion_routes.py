"""Optionale Teilstrecken für feste Tage, individuelle Regeln und einzelne Dienste."""

from alembic import op
import sqlalchemy as sa

revision = '1d4738b85fe3'
down_revision = '07b824e2e4e6'
branch_labels = None
depends_on = None

columns = (('companions', 'weekly_routes'), ('companion_custom_schedules', 'route'),
           ('companion_schedules', 'route'))


def upgrade():
    for table, field in columns:
        op.add_column(table, sa.Column(field, sa.JSON(), nullable=True))


def downgrade():
    for table, field in reversed(columns):
        op.drop_column(table, field)
