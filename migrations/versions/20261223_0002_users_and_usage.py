"""users, llm_usage, the limited app role and row-level security

Revision ID: 0002
Revises: 0001
"""

import os

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- 1. The limited login the API and worker will use -------------------
    # Not a superuser, not the table owner: row-level security applies to it.
    op.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'agenx_app') THEN
                CREATE ROLE agenx_app LOGIN;
            END IF;
        END $$;
    """)
    password = os.environ["APP_DB_PASSWORD"].replace("'", "''")  # escape quotes
    op.execute(f"ALTER ROLE agenx_app PASSWORD '{password}'")

    # --- 2. users: one row per person ---------------------------------------
    op.execute("""
        CREATE TABLE users (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            google_sub  text NOT NULL UNIQUE,   -- Google's stable id for the person
            email       text NOT NULL,
            locale      text NOT NULL DEFAULT 'en',
            status      text NOT NULL DEFAULT 'active',
            created_at  timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE ON users TO agenx_app")

    # --- 3. llm_usage: one row per model call, per user ----------------------
    op.execute("""
        CREATE TABLE llm_usage (
            id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            module         text NOT NULL,
            model          text NOT NULL,
            input_tokens   integer NOT NULL,
            output_tokens  integer NOT NULL,
            cost_usd       numeric(12, 6) NOT NULL,
            trace_id       text,
            created_at     timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX llm_usage_user_day ON llm_usage (user_id, created_at)")

    # Append-only for the app: it may read and add rows, never edit or delete.
    op.execute("GRANT SELECT, INSERT ON llm_usage TO agenx_app")

    # --- 4. Row-level security on llm_usage -----------------------------------
    op.execute("ALTER TABLE llm_usage ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE llm_usage FORCE ROW LEVEL SECURITY")
    # A row is visible/writable only when its user_id equals the user the app
    # announced for this transaction. If none was announced, the setting is
    # empty, NULLIF turns it into NULL, and "= NULL" matches no row at all.
    op.execute("""
        CREATE POLICY user_isolation ON llm_usage
        USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS llm_usage")
    op.execute("DROP TABLE IF EXISTS users")
    op.execute("DROP OWNED BY agenx_app")  # revoke whatever is left
    op.execute("DROP ROLE IF EXISTS agenx_app")
