"""Quittungen der optionalen Registrierung, ohne Fremdschlüssel zum gelöschten Kind."""

from alembic import op
import sqlalchemy as sa

revision = "8d66bc251eb1"
down_revision = "1d4738b85fe3"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "registration_transfer",
        sa.Column("participant_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("transfer", sa.String(36), unique=True),
        sa.Column("deleted", sa.BigInteger),
        sa.Column("snapshot", sa.JSON(none_as_null=True)),
    )


def downgrade():
    op.drop_table("registration_transfer")
