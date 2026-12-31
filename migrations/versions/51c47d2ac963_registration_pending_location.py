"""Allow registration when the address service is temporarily unavailable."""

from alembic import op
import sqlalchemy as sa

revision = '51c47d2ac963'
down_revision = '1d4738b85fe3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('prospects') as batch:
        batch.alter_column('latitude', existing_type=sa.Float(), nullable=True)
        batch.alter_column('longitude', existing_type=sa.Float(), nullable=True)
        batch.add_column(sa.Column('pending_address', sa.String(250), nullable=True))
        batch.add_column(sa.Column('privacy_acknowledged_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('share_interest_area', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    connection = op.get_bind()
    if connection.scalar(sa.text('SELECT COUNT(*) FROM prospects WHERE latitude IS NULL OR longitude IS NULL')):
        raise RuntimeError('Vor dem Downgrade offene Adressen zuordnen oder die betreffenden Anmeldungen löschen.')
    with op.batch_alter_table('prospects') as batch:
        batch.drop_column('share_interest_area')
        batch.drop_column('privacy_acknowledged_at')
        batch.drop_column('pending_address')
        batch.alter_column('longitude', existing_type=sa.Float(), nullable=False)
        batch.alter_column('latitude', existing_type=sa.Float(), nullable=False)
