"""One device endpoint per walking bus."""
from alembic import op

revision = '51cd0402bced'
down_revision = '67625e0a0a5e'
branch_labels = None
depends_on = None


def upgrade():
    # Keep one set of preferences, never combine different users' choices.
    op.execute("""
        DELETE FROM push_subscription WHERE id IN (
            SELECT id FROM (
                SELECT s.id, row_number() OVER (
                    PARTITION BY s.walking_bus_id, s.endpoint
                    ORDER BY EXISTS (
                        SELECT 1 FROM auth_tokens t
                        WHERE t.walking_bus_id = s.walking_bus_id
                          AND t.token_identifier = s.token_identifier
                          AND t.is_active AND t.expires_at > CURRENT_TIMESTAMP
                    ) DESC, s.created_at DESC NULLS LAST, s.id DESC
                ) AS position
                FROM push_subscription s
            ) ranked WHERE position > 1
        )
    """)
    op.create_unique_constraint('uq_push_bus_endpoint', 'push_subscription',
                                ['walking_bus_id', 'endpoint'])


def downgrade():
    op.drop_constraint('uq_push_bus_endpoint', 'push_subscription', type_='unique')
