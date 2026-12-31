"""Persist the registration school's editable profile."""

from alembic import op
import sqlalchemy as sa

revision = '79e8a1627d30'
down_revision = '51c47d2ac963'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'registration_school_profile',
        sa.Column('id', sa.Integer(), primary_key=True, nullable=False),
        sa.Column('settings', sa.JSON(), nullable=False),
        sa.CheckConstraint('id = 1', name='ck_registration_school_singleton'),
    )


def downgrade():
    op.drop_table('registration_school_profile')
