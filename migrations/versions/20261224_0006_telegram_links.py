"""telegram_links and one-time link codes

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

OWNS_OWN_ROWS = "user_id = NULLIF(current_setting('app.user_id', true), '')::uuid"


def upgrade() -> None:
    # A chat belongs to one user and a user has one chat (both columns unique).
    op.execute("""
        CREATE TABLE telegram_links (
            telegram_chat_id  bigint PRIMARY KEY,
            user_id           uuid NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            created_at        timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Only a hash of the code is stored, like a password: a leaked table has no usable codes.
    op.execute("""
        CREATE TABLE telegram_link_codes (
            code_hash   text PRIMARY KEY,
            user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at  timestamptz NOT NULL,
            created_at  timestamptz NOT NULL DEFAULT now()
        )
    """)

    # The app may read and delete its own link, and create/replace its own codes.
    # It can NOT create a link: that happens only inside redeem_link_code() below.
    op.execute("GRANT SELECT, DELETE ON telegram_links TO agenx_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON telegram_link_codes TO agenx_app")

    for table in ("telegram_links", "telegram_link_codes"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY user_isolation ON {table} USING ({OWNS_OWN_ROWS})")
        # The owner (tests, and the functions below) may touch every row; see migration 0003.
        op.execute(f"""
            DO $$ BEGIN
                EXECUTE format(
                    'CREATE POLICY owner_all ON {table} TO %I USING (true) WITH CHECK (true)',
                    current_user
                );
            END $$;
        """)
    # redeem_link_code() writes the audit row itself, so the link and its record are atomic.
    op.execute("""
        DO $$ BEGIN
            EXECUTE format(
                'CREATE POLICY owner_inserts ON audit_log FOR INSERT TO %I WITH CHECK (true)',
                current_user
            );
        END $$;
    """)

    # The bot knows only a chat id and a code, not a user, so no identity can be announced.
    # This function runs with the owner's rights. The DELETE ... RETURNING makes the code
    # single-use even when several redemptions race: only one gets the row.
    op.execute("""
        CREATE FUNCTION redeem_link_code(p_code_hash text, p_chat_id bigint) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE v_user uuid;
        BEGIN
            DELETE FROM telegram_link_codes
             WHERE code_hash = p_code_hash AND expires_at > now()
            RETURNING user_id INTO v_user;
            IF v_user IS NULL THEN
                RETURN NULL;
            END IF;
            -- Move, don't duplicate: free this user's old chat and this chat's old user.
            DELETE FROM telegram_links WHERE user_id = v_user OR telegram_chat_id = p_chat_id;
            INSERT INTO telegram_links (telegram_chat_id, user_id) VALUES (p_chat_id, v_user);
            INSERT INTO audit_log (user_id, action, target)
            VALUES (v_user, 'telegram.linked', 'chat:' || p_chat_id);
            RETURN v_user;
        END
        $$
    """)
    # Which user owns this chat? Disabled users resolve to nobody.
    op.execute("""
        CREATE FUNCTION user_for_chat(p_chat_id bigint) RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT l.user_id FROM telegram_links l
            JOIN users u ON u.id = l.user_id
            WHERE l.telegram_chat_id = p_chat_id AND u.status = 'active'
        $$
    """)
    for fn in ("redeem_link_code(text, bigint)", "user_for_chat(bigint)"):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO agenx_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS user_for_chat(bigint)")
    op.execute("DROP FUNCTION IF EXISTS redeem_link_code(text, bigint)")
    op.execute("DROP POLICY IF EXISTS owner_inserts ON audit_log")
    op.execute("DROP TABLE IF EXISTS telegram_link_codes")
    op.execute("DROP TABLE IF EXISTS telegram_links")
