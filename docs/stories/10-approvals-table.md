# 10 Approvals table bound to a payload hash

Status: todo
Stage: 1.5 (bridge). Depends on: nothing from 01 to 09 technically; run after 09 so the order matches the plan.

## Goal
Store a person's Yes/No decision about one specific proposed action in a database table, bound to a hash of the exact payload, so a payload changed after approval is refused. This is the shared core for every side effect.

## Requirement IDs
FR-65 (approval record bound to a hash of the exact payload; a changed payload is refused), FR-63 (RLS on every per-user table).

## Context
- Migration 0009 creates `approvals`: `id bigint identity primary key`, `user_id uuid not null references users(id) on delete cascade`, `kind text not null` (for example `shortlist`), `payload_hash text not null` (SHA-256 hex of a canonical JSON form of the payload), `summary text not null` (short human text shown in Telegram; no secrets), `status text not null default 'pending'` with a CHECK in (`pending`,`approved`,`rejected`), `created_at`, `decided_at timestamptz null`, `expires_at timestamptz not null`. Index on `(user_id, status)`.
- Grants and RLS: copy the exact shape of `migrations/versions/20261225_0007_oauth_tokens.py` (GRANT SELECT, INSERT, UPDATE to `agenx_app`, ENABLE and FORCE RLS, `user_isolation` policy on `user_id = NULLIF(current_setting('app.user_id', true), '')::uuid`, `owner_all` policy for the owner; grant usage on the id sequence). No DELETE grant (append-only history).
- New `src/agenx/approvals.py`:
  - `payload_hash(payload: dict) -> str` canonical JSON (sorted keys, no spaces) then SHA-256.
  - `create_approval(user_id, kind, payload, summary, ttl) -> int`.
  - `decide(user_id, approval_id, approve: bool) -> Decision` where Decision says `recorded`, `already_decided` (idempotent: second tap changes nothing) or `expired`/`not_found`. Uses `user_session`, so another user's id is simply not found. Writes an audit row via `record_audit`.
  - `require_approved(user_id, approval_id, payload) -> None` raises `ApprovalRefused` unless the row is approved, not expired and the hash of `payload` equals the stored hash. This is the function side effects call.
- Callback data used later is the approval id only. The table is the source of truth; nothing trusted travels in the button.
- `tests/test_migrations.py` runs a full downgrade; downgrade drops the table.

## Files to touch (3)
1. `tests/test_approvals.py` (new)
2. `migrations/versions/20261226_0009_approvals.py` (new)
3. `src/agenx/approvals.py` (new)

## Tests first
- `payload_hash` is stable across key order and differs for a changed value.
- Create then approve then `require_approved` with the same payload passes.
- Same payload with one field changed after approval raises `ApprovalRefused`.
- Rejected, pending and expired approvals are refused by `require_approved`.
- Deciding twice: second call returns `already_decided` and does not flip the first decision.
- User B cannot decide or even see user A's approval (returns `not_found`), RLS check via direct query as B shows zero rows.
- App role cannot DELETE from approvals.
- An audit row is written for a decision.

## Acceptance criteria
1. `alembic upgrade head`, `alembic downgrade 0008`, `alembic upgrade head` succeed on postgres-test.
2. `pytest tests/test_approvals.py tests/test_migrations.py -q` passes.
3. Full `pytest -q`, `ruff`, `mypy` clean.

## Out of scope
Telegram handling (story 11), which actions need approval, sending mail, undo, per-kind payload schemas, a web UI for approvals.
