# 04 Wrapper can run with caps off (usage still recorded)

Status: todo
Stage: 1.5 (bridge). Depends on: 01.

## Goal
On the dev machine the user does not want the spend caps to block work. Give `LLMWrapper` a switch that skips the cap checks while still recording every call. The setting and the production guard come in story 05.

## Requirement IDs
FR-60 (caps) only in the sense of keeping the mechanism intact; euro caps and max-users are explicitly deferred. FR-61 (usage always recorded).

## Context
- `LLMWrapper.__init__` currently requires both caps ("a forgotten cap would mean no limit"). Keep both required. Add a keyword `caps_enforced: bool = True`. Making the default True and requiring the caller to say False explicitly keeps the safe behaviour for every existing caller and test.
- When `caps_enforced` is False, `call()` and `chat()` skip the two cap queries (and the refusal) but still insert the `llm_usage` row and log one INFO line per process start (not per call) saying caps are off.
- The cap check shares a helper with `chat()` from story 01; change it in one place.

## Files to touch (2)
1. `tests/test_llm_wrapper.py` (add cases; chat cases may live in `tests/test_llm_chat.py` instead if simpler, still one test file in the batch plus the wrapper)
2. `src/agenx/llm/wrapper.py`

## Tests first
- With `caps_enforced=False` and a user already over the daily cap, `call()` and `chat()` both succeed and write a row.
- With `caps_enforced=True` (default) the existing refusal tests still pass unchanged.
- With caps off, the global monthly query is not executed (assert via a counting fake or by checking the call still works when `global_spend_this_month` would exceed the cap).

## Acceptance criteria
1. `pytest tests/test_llm_wrapper.py tests/test_llm_chat.py -q` passes.
2. Full `pytest -q`, `ruff`, `mypy` clean.
3. Constructing `LLMWrapper(provider, user_daily_cap_usd=..., global_monthly_cap_usd=...)` without the new keyword still enforces caps.

## Out of scope
Reading the setting, the production guard (story 05), euro caps, per-application ceiling, max-users.
