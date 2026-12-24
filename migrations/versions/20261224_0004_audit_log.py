"""audit_log: an append-only record of who did what

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE audit_log (
            id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            action      text NOT NULL,           -- e.g. 'telegram.linked', 'login'
            target      text,                    -- what it acted on, e.g. 'chat:42'
            details     jsonb NOT NULL DEFAULT '{}',  -- small facts only, never message bodies
            trace_id    text,
            created_at  timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX audit_log_user_time ON audit_log (user_id, created_at)")

    # Append-only for the app, exactly like llm_usage: read and add, never edit or delete.
    op.execute("GRANT SELECT, INSERT ON audit_log TO agenx_app")

    # Same isolation rule as llm_usage: you see and write only your own rows.
    op.execute("ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_log FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY user_isolation ON audit_log
        USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS audit_log")
