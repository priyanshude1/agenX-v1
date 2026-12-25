"""oauth_tokens: encrypted refresh tokens for services we call on a user's behalf

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

OWNS_OWN_ROWS = "user_id = NULLIF(current_setting('app.user_id', true), '')::uuid"


def upgrade() -> None:
    # One token per user per provider. The token is stored ENCRYPTED (see agenx.oauth_tokens):
    # this column holds ciphertext, never the token itself.
    op.execute("""
        CREATE TABLE oauth_tokens (
            id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id            uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            provider           text NOT NULL,
            scopes             text NOT NULL,
            refresh_token_enc  text NOT NULL,
            created_at         timestamptz NOT NULL DEFAULT now(),
            updated_at         timestamptz NOT NULL DEFAULT now(),
            UNIQUE (user_id, provider)
        )
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON oauth_tokens TO agenx_app")
    op.execute("GRANT USAGE ON SEQUENCE oauth_tokens_id_seq TO agenx_app")
    op.execute("ALTER TABLE oauth_tokens ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE oauth_tokens FORCE ROW LEVEL SECURITY")
    # Own rows only, for reading and writing (the policy also guards INSERT and UPDATE).
    op.execute(f"CREATE POLICY user_isolation ON oauth_tokens USING ({OWNS_OWN_ROWS})")
    # The owner (tests, migrations) may touch every row; see migration 0003.
    op.execute("""
        DO $$ BEGIN
            EXECUTE format(
                'CREATE POLICY owner_all ON oauth_tokens TO %I USING (true) WITH CHECK (true)',
                current_user
            );
        END $$;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS oauth_tokens")
