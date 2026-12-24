"""global_spend_this_month(): the one total the app may read across all users

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Row-level security hides other users' rows from the app login, which is
    # exactly what we want, except for the platform-wide monthly cap, which needs
    # the total over everyone. A SECURITY DEFINER function runs with its owner's
    # rights, so it can add up all rows and hand back ONE number. The app still
    # cannot read anybody's individual rows.
    #
    # FORCE ROW LEVEL SECURITY also binds the table owner (superusers excepted).
    # So the owner gets an explicit read-everything policy; otherwise, on a host
    # where the owner is not a superuser, the function would silently see zero
    # rows and the cap would never trigger.
    op.execute("""
        DO $$ BEGIN
            EXECUTE format(
                'CREATE POLICY owner_reads_all ON llm_usage FOR SELECT TO %I USING (true)',
                current_user
            );
        END $$;
    """)
    op.execute("""
        CREATE FUNCTION global_spend_this_month() RETURNS numeric
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage
            WHERE created_at >= date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION global_spend_this_month() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION global_spend_this_month() TO agenx_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS global_spend_this_month()")
    op.execute("DROP POLICY IF EXISTS owner_reads_all ON llm_usage")
