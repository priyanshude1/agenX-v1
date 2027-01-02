# 06 Add the stage 1.5 dependencies

Status: done
Stage: 1.5 (bridge). Depends on: nothing code-wise (can be done right after 05; kept here so the lockfile changes in one small step).

## Goal
Declare and lock the libraries the job module needs, so later stories only write code: `pydantic` (listed explicitly, today only a transitive dependency), `langchain-core` (pydantic parsers and tool schemas), `langgraph` (agent graphs), `pgvector` (vector column type for SQLAlchemy). No Gemini SDK: Gemini is called through `httpx`, already a dependency.

## Requirement IDs
Enables FR-12 to FR-27 agent work and FR-63 vector queries. Platform spec stack (LangChain/LangGraph).

## Context
- `pyproject.toml` lists dependencies; `uv.lock` is regenerated with `python -m uv lock` run outside the venv (uv is not inside it). CI installs from the lock.
- The wrapper stays the only gate to a model. Do not add `langchain-anthropic` or any provider package.
- The user commits and pushes themselves.

## Files to touch (code files: 1; config files: 2)
1. `tests/test_dependencies.py` (new): imports `pydantic`, `langchain_core`, `langgraph`, `pgvector.sqlalchemy` and asserts `pydantic.VERSION` major is 2. Fails before the install, passes after.
2. `pyproject.toml` (config, not code)
3. `uv.lock` (generated, not hand-edited)

## Tests first
Write `tests/test_dependencies.py`, run it, see it fail with ModuleNotFoundError, then add the dependencies.

## Acceptance criteria
1. `python -m uv lock` succeeds and `uv.lock` shows the four packages.
2. `pytest tests/test_dependencies.py -q` passes in the venv after `uv sync` (or the project's usual install command).
3. A search shows `anthropic` is still imported only under `src/agenx/llm/` and nothing imports `langchain_anthropic`.
4. Full `pytest -q`, `ruff`, `mypy` clean (mypy strict must not choke on the new imports; if a package lacks types add the narrowest override in `pyproject.toml` and say so).

## Out of scope
Using langchain or langgraph in any code, the Gmail client libraries (later), any Docker image changes beyond what the lock already drives.
