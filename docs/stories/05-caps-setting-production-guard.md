# 05 CAPS_ENABLED setting and the production guard

Status: done
Stage: 1.5 (bridge). Depends on: 04.

## Goal
A `CAPS_ENABLED` setting (default true) that turns caps off for the dev machine, wired into `build_llm_wrapper`, and a hard refusal to disable caps when `ENVIRONMENT=production`.

## Requirement IDs
FR-60 (caps must hold where it matters). Decision recorded in `docs/STATUS.md`: dev runs with caps off, euro caps deferred.

## Context
- `src/agenx/config.py` `Settings` has `environment: str = "local"` and USD caps. Add `caps_enabled: bool = True` and a pydantic model validator: if `environment` equals `production` (case-insensitive) and `caps_enabled` is False, raise a validation error at startup. Failing at startup, not at first call, is deliberate.
- `build_llm_wrapper` in `src/agenx/llm/anthropic_provider.py` passes `caps_enforced=settings.caps_enabled` (story 04's keyword).
- Tests build `Settings` directly with explicit values (see how existing tests do it); do not rely on the real `.env`.

## Files to touch (3)
1. `tests/test_config_caps.py` (new)
2. `src/agenx/config.py`
3. `src/agenx/llm/anthropic_provider.py`

## Tests first
- `Settings(environment="production", caps_enabled=False, ...)` raises a validation error whose message names the setting.
- `environment="local"` with caps off is accepted; default (nothing set) has caps enabled.
- `Production` and `PRODUCTION` spelled differently are also refused.
- `build_llm_wrapper` with caps off yields a wrapper that does not refuse an over-cap user (use a fake key; no network, provider never called).
- `build_llm_wrapper` with defaults enforces caps.

## Acceptance criteria
1. `pytest tests/test_config_caps.py tests/test_anthropic_provider.py -q` passes.
2. `ENVIRONMENT=production CAPS_ENABLED=false python -c "from agenx.config import Settings; Settings()"` exits with an error (run with the required other variables present; report real output).
3. Full `pytest -q`, `ruff`, `mypy` clean.

## Out of scope
Euro caps, max-users setting, per-application ceiling, changing the default cap amounts.
