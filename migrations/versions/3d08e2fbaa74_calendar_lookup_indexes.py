"""Index calendar reads by bus, date range and participant."""
from alembic import op

revision = '3d08e2fbaa74'
down_revision = 'ab41d96c0524'
branch_labels = None
depends_on = None

# Both access patterns matter: a whole bus for a day and one person for weeks.
# Keep these non-unique so legacy installations with duplicate rows can upgrade.
INDEXES = (
    ('ix_calendar_bus_date', 'calendar_status', ['walking_bus_id', 'date']),
    ('ix_calendar_bus_person_date', 'calendar_status', ['walking_bus_id', 'participant_id', 'date']),
    ('ix_override_bus_date', 'walking_bus_override', ['walking_bus_id', 'date']),
    ('ix_note_bus_date', 'daily_note', ['walking_bus_id', 'date']),
    ('ix_companion_schedule_bus_date', 'companion_schedules', ['walking_bus_id', 'date']),
)


def upgrade():
    for name, table, columns in INDEXES:
        op.create_index(name, table, columns)


def downgrade():
    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)
