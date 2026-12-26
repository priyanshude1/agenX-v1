# 03 Cost attribution columns

Status: todo
Stage: 1.5 (bridge). Depends on: 01 (and 02 for the shared `chat()` signature).

## Goal
Record which job application and which agent each model call belongs to, so cost per application and per agent can be shown later.

## Requirement IDs
FR-28 (cost recorded against application and user), FR-61 (cost per application and per agent; sum of application costs equals the day's spend).

## Context
- `llm_usage` (migration 0002) has user_id, module, model, tokens, cost_usd, trace_id, created_at. It is append-only for `agenx_app` (SELECT, INSERT) with RLS on user_id (policy from 0003 covers all columns, no policy change needed).
- Migration 0008 adds nullable `application_id uuid` and `agent text`. No foreign key on `application_id`: the applications table does not exist yet (job module data model comes later). Add an index on `(user_id, application_id)`.
- `LLMWrapper.call()` and `chat()` accept optional `application_id: UUID | None` and `agent: str | None` and write them in `RECORD_USAGE`. `chat()` also forwards them as tags to the provider's `trace_meta` (from story 02).
- `tests/test_migrations.py` runs `alembic downgrade base` and back; make sure downgrade drops the two columns and the test still passes.

## Files to touch (3)
1. `tests/test_llm_chat.py` or `tests/test_llm_wrapper.py` (add attribution tests to whichever already holds the matching call style; one test file only)
2. `migrations/versions/20261226_0008_usage_attribution.py`
3. `src/agenx/llm/wrapper.py`

## Tests first
- `call()` and `chat()` with `application_id` and `agent` store both on the row; without them both are NULL.
- A different user cannot see the row (RLS) even if they know the application id.
- Sum of `cost_usd` grouped by `application_id` for one user equals the sum of that user's rows with an application id.
- Existing rows still readable after upgrade (columns null).

## Acceptance criteria
1. `alembic upgrade head` then `alembic downgrade 0007` then `upgrade head` all succeed against postgres-test.
2. `pytest -q` passes in full, including `tests/test_migrations.py`.
3. `ruff` and `mypy` clean.

## Out of scope
Euro conversion and per-application cost ceilings (deferred), usage screen, a foreign key to applications, backfilling old rows.
