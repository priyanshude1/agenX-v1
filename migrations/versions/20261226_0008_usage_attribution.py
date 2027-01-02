"""llm_usage: which job application and which agent each model call belongs to

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Both nullable: old rows and non-job calls have neither. No foreign key on
    # application_id because the applications table does not exist yet. The RLS policy
    # from 0003 covers every column, so it needs no change.
    op.execute("ALTER TABLE llm_usage ADD COLUMN application_id uuid")
    op.execute("ALTER TABLE llm_usage ADD COLUMN agent text")
    op.execute("CREATE INDEX llm_usage_user_application ON llm_usage (user_id, application_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS llm_usage_user_application")
    op.execute("ALTER TABLE llm_usage DROP COLUMN IF EXISTS agent")
    op.execute("ALTER TABLE llm_usage DROP COLUMN IF EXISTS application_id")
