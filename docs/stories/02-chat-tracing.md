# 02 Tracing for chat calls, trace ids, flush

Status: done
Stage: 1.5 (bridge). Depends on: 01.

## Goal
Make LangSmith traces useful for agents: a trace of a `chat()` call shows messages, tools and tool calls, carries tags (module, hashed user, agent, application) and its id is stored in `llm_usage.trace_id` (never filled today). Also be able to flush the tracing client at shutdown so short-lived processes do not lose traces.

## Requirement IDs
FR-61 (cost visibility, link usage to trace), job spec observability requirements (trace per agent step), platform spec "tracing optional, no content unless LANGSMITH_SEND_CONTENT=true".

## Context
- `src/agenx/llm/tracing.py` has `build_tracing_client(settings)` (None when `LANGSMITH_TRACING` is off) and `TracedProvider`, which wraps `complete()` in `ls.trace(...)`. Content privacy: inputs/outputs are hidden by the client unless `LANGSMITH_SEND_CONTENT=true`. Numbers (tokens) and metadata stay visible.
- Add `TracedProvider.chat()` that delegates to the inner provider's `chat()` and traces name `llm.chat`, inputs `{messages, system, tools}`, outputs `{text, tool_calls}`, metadata model/max_tokens/stop_reason/token counts.
- Tags/metadata: module, `user_hash` (a short SHA-256 of the user id, never the raw id or email), `agent`, `application_id` when given. The provider interface therefore needs an optional `trace_meta: dict[str, str]` argument on `chat()` (default none); the wrapper builds it from its own arguments. Keep `complete()` unchanged.
- Trace id: `ChatProviderResult` and `ProviderResult` get an optional `trace_id: str | None = None`; `TracedProvider` fills it from the run id; the wrapper stores it in `llm_usage.trace_id` (column already exists, no migration).
- Flush: add `LLMWrapper.flush()` that calls `flush()` on the provider when it has one; `TracedProvider.flush()` calls `client.flush()`. Wiring it into worker/bot shutdown is story 09.
- Tests use the existing technique in `tests/test_llm_tracing.py`: a fake requests `session` captures what would be sent, no network.

## Files to touch (3)
1. `tests/test_llm_tracing.py` (extend)
2. `src/agenx/llm/tracing.py`
3. `src/agenx/llm/wrapper.py` (small: pass `trace_meta`, store `trace_id`, add `flush()`)

## Tests first
- Chat call with content hidden: captured payload has no message text, no tool arguments, but has model, token counts and tags.
- Same with `LANGSMITH_SEND_CONTENT=true`: messages and tool calls appear.
- Tags contain a user hash and not the raw user id or email.
- After a traced chat call, the `llm_usage` row has a non-null `trace_id`; with tracing off it is null.
- `flush()` on a wrapper whose provider has no `flush` does nothing and does not raise.
- Tracing failure (client raising) must not break the model call (match existing behaviour for `complete()`; add a test if it is not already covered).

## Acceptance criteria
1. `pytest tests/test_llm_tracing.py tests/test_llm_chat.py -q` passes.
2. Full `pytest -q`, `ruff format . && ruff check .`, `mypy` clean.
3. A grep of the captured payload in the hidden-content test finds none of the test message strings.
4. Optional live check (opt-in): with `LANGSMITH_TRACING=true` and a real key, one real chat call appears in the LangSmith project. Report it honestly or say skipped.

## Out of scope
application_id/agent as database columns (03), nested agent run trees (later, with the agent graphs), LangSmith datasets/evals, wiring flush into worker/bot (09).
