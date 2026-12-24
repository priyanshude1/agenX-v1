"""users: row-level security, and sign-in only through find_or_create_user()

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Each user can see only their own row. Same rule as every other user table.
    op.execute("ALTER TABLE users ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE users FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY user_isolation ON users
        USING (id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    """)
    # The owner (migrations, tests, and the function below) may touch every row.
    # Needed because FORCE also binds a non-superuser owner; see migration 0003.
    op.execute("""
        DO $$ BEGIN
            EXECUTE format(
                'CREATE POLICY owner_all ON users TO %I USING (true) WITH CHECK (true)',
                current_user
            );
        END $$;
    """)

    # 2. Tighten what the app login may do. No direct INSERT: accounts are created
    #    only through find_or_create_user(). UPDATE is limited to the one column a
    #    user may change themselves, so nobody can edit status or google_sub.
    op.execute("REVOKE INSERT, UPDATE ON users FROM agenx_app")
    op.execute("GRANT UPDATE (locale) ON users TO agenx_app")

    # 3. The one door for signing in. At login we only know the Google account, not
    #    which user it is, so no identity can be announced yet; the function runs
    #    with the owner's rights, finds or creates the row, and returns just the id.
    #    ON CONFLICT makes simultaneous first sign-ins safe: one row, same id.
    #    A disabled user matches the conflict but fails the WHERE, so no id comes back.
    op.execute("""
        CREATE FUNCTION find_or_create_user(p_google_sub text, p_email text) RETURNS uuid
        LANGUAGE sql SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            INSERT INTO users (google_sub, email) VALUES (p_google_sub, p_email)
            ON CONFLICT (google_sub) DO UPDATE SET email = EXCLUDED.email
                WHERE users.status = 'active'
            RETURNING id
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION find_or_create_user(text, text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION find_or_create_user(text, text) TO agenx_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS find_or_create_user(text, text)")
    op.execute("REVOKE UPDATE (locale) ON users FROM agenx_app")
    op.execute("GRANT INSERT, UPDATE ON users TO agenx_app")
    op.execute("DROP POLICY IF EXISTS owner_all ON users")
    op.execute("DROP POLICY IF EXISTS user_isolation ON users")
    op.execute("ALTER TABLE users NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE users DISABLE ROW LEVEL SECURITY")
