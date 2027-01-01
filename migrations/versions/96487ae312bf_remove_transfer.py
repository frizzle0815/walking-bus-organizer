"""Rückbau der technischen Quittungen. Die Teilnehmer bleiben unverändert."""
from alembic import op
import sqlalchemy as sa

revision = "96487ae312bf"
down_revision = "8d66bc251eb1"
branch_labels = depends_on = None


def upgrade():
    op.drop_table("registration_transfer")


def downgrade():
    op.create_table(
        "registration_transfer",
        sa.Column("participant_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("transfer", sa.String(36), unique=True),
        sa.Column("deleted", sa.BigInteger),
        sa.Column("snapshot", sa.JSON(none_as_null=True)),
    )
