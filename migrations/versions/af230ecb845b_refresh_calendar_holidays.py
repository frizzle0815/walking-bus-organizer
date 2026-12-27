"""Invalidate the old 12-month cache without removing usable holidays."""

from alembic import op

revision = 'af230ecb845b'
down_revision = '3d08e2fbaa74'
branch_labels = None
depends_on = None


def upgrade():
    # The scheduler replaces this cache marker only after both feeds succeed.
    # This also restores holidays already removed earlier this month.
    op.execute("UPDATE school_holidays SET last_update = '1970-01-01'")


def downgrade():
    # The previous scheduler can repopulate its own shorter time range.
    op.execute("UPDATE school_holidays SET last_update = '1970-01-01'")
