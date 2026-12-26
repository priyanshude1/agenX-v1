# 08 Prove vectors and per-user similarity search under RLS

Status: todo
Stage: 1.5 (bridge). Depends on: 06, 07.

## Goal
Prove, before any real table depends on it, that a pgvector column round-trips through SQLAlchemy async + asyncpg and that a nearest-neighbour search only ever returns the calling user's rows because of row-level security. Provide one tiny helper so later tables do not each rediscover how to do this.

## Requirement IDs
FR-63 (retrieval filters by user before ranking; a two-user test returns no cross-user rows from any vector query).

## Context
- The `vector` extension already exists (migration 0001). Postgres-test is the throwaway database on 5433.
- No new production table in this story. The test creates its own throwaway table as the owner (for example `vec_probe(id, user_id, embedding vector(768), body text)`), grants it to `agenx_app`, enables and forces RLS with the same policy shape as migration 0007 (`user_isolation` using `NULLIF(current_setting('app.user_id', true), '')::uuid`, plus `owner_all`), and drops it afterwards. Copy the exact SQL shape from `migrations/versions/20261225_0007_oauth_tokens.py`.
- Queries run through `user_session(user_id)` from `src/agenx/db.py`, which sets the identity per transaction.
- Helper `src/agenx/vectors.py` (small): `EMBEDDING_DIM` re-export is not needed; provide `nearest(session, table_sql_fragment...)` only if it stays under about 30 lines. A simpler acceptable form: a function that formats a Python `list[float]` into the literal Postgres accepts and the cosine-distance operator `<=>` constant. If a helper is not clearly useful after writing the test, skip it and say so (then the story touches 1 file).
- Use `FakeEmbedder` from story 07 to produce vectors.
- Also check an index suggestion in a comment only: HNSW with `vector_cosine_ops`; no index is created in this story.

## Files to touch (2)
1. `tests/test_vector_rls.py` (new)
2. `src/agenx/vectors.py` (new, optional as above)

## Tests first
- Insert a row with a vector for user A, read it back: same length, values within float tolerance.
- Users A and B each have rows; A's nearest-neighbour query (`ORDER BY embedding <=> :q LIMIT 5`) returns only A's rows even when B's row is the exact match.
- With no identity set (plain session), the query returns zero rows.
- Inserting a row for another user's id as A is rejected by the policy.

## Acceptance criteria
1. `pytest tests/test_vector_rls.py -q` passes against postgres-test.
2. The throwaway table is gone afterwards (`\dt` on the test DB shows no `vec_probe`), including when a test fails (fixture cleans up).
3. Full `pytest -q`, `ruff`, `mypy` clean; `tests/test_migrations.py` still passes (no migration was added).

## Out of scope
The real facts, style and posting tables (job module data model), index creation, embedding real data, hybrid keyword search.
