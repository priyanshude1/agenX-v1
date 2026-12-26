# 01 Chat call in the wrapper and provider

Status: done
Stage: 1.5 (bridge). Depends on: nothing (stage 1 is done).

## Goal
Agents need more than "one prompt in, one string out". Add `LLMWrapper.chat(...)`: multi-turn messages, an optional system prompt, optional tools, and optional structured output (the answer is parsed into a pydantic class). It sits next to the old `call()`, which stays untouched, so the 109 existing tests keep passing.

## Requirement IDs
Foundation for FR-8 to FR-27 style agents (scorer returns a structured `PostingSummary`, drafter uses tools), FR-62 (model routing via hard_step), FR-63/FR-28 indirectly (usage is still recorded). Platform spec section 5 (single LLM gate).

## Context
- `src/agenx/llm/wrapper.py` is the only gate to a model: check caps (daily per user, monthly global), call provider, record `llm_usage`. `call()` does exactly this for a single prompt. `chat()` repeats the same four steps. Share the cap check and the record step in small private helpers so both methods use one copy.
- New types in `wrapper.py` (names are fixed by the existing draft test): `ToolSpec(name, description, input_schema)`, `ToolCall(id, name, arguments)`, `ChatProviderResult(text, tool_calls, stop_reason, input_tokens, output_tokens)`, `LLMOutputInvalid(AgenxError)`. `LLMResult` gains `tool_calls`, `stop_reason`, `parsed` (all defaulted so `call()` is unchanged).
- Provider side: a provider gets a new `chat(model, messages, system, tools, forced_tool, max_tokens)` method. The old `complete()` stays. If a provider has no `chat`, the wrapper raises `LLMProviderError` whose message mentions "chat".
- Structured output: when `response_schema` (a pydantic class) is given, the wrapper offers `response_schema.model_json_schema()` as one extra tool named `submit_answer` and sets `forced_tool="submit_answer"`. The reply must contain that tool call; its arguments are validated with the schema. Missing call or invalid arguments raise `LLMOutputInvalid`, but the usage row is written first (tokens were spent).
- Tool-only replies have empty text. The existing check in `AnthropicProvider.complete()` that raises on empty text must not apply to `chat()` when the reply has tool calls.
- Hard step rule is unchanged: Haiku unless `hard_step` is given, then Sonnet.
- Only pydantic is used (already a dependency through pydantic-settings; list `pydantic` explicitly in a later story). No langchain here.
- `src/agenx/llm/anthropic_provider.py` is the only file allowed to import `anthropic`. Map messages, `tools` (`input_schema`) and `tool_choice={"type":"tool","name":...}` for the forced tool; read `tool_use` blocks into `ToolCall`. Keep the effort setting from `EFFORT`. A forced tool call cannot be combined with extended thinking, so do not enable thinking on that path (check the SDK docs; add a note in the code if the effort setting must be omitted).

## Files to touch (3)
1. `tests/test_llm_chat.py` (exists as an unrun first draft; review it, run it, finish gaps, do not rewrite)
2. `src/agenx/llm/wrapper.py`
3. `src/agenx/llm/anthropic_provider.py`

## Tests first
The draft already covers: text reply plus recorded cost (0.00035 for 1000 in / 500 out on Haiku), messages/system/hard_step reaching the provider, tool calls and a tool-only reply, structured parse, invalid structured output still recording usage, missing forced call, cap refusing before the provider is reached, provider failure costing nothing, provider without `chat`. Add before implementing:
- `AnthropicProvider.chat()` against a fake `AsyncAnthropic` client (add to `tests/test_anthropic_provider.py` only if the draft file would get unwieldy; otherwise put these in `tests/test_llm_chat.py`, keeping the file count at 3): request carries `tools` and `tool_choice`, a reply with only a `tool_use` block yields a `ToolCall` and empty text, a refusal raises `LLMProviderError`.

## Acceptance criteria
1. `pytest tests/test_llm_chat.py -q` passes (postgres-test on 5433 running).
2. `pytest -q` shows the previous 109 tests still pass (1 skipped live test is expected) plus the new ones.
3. A structured call whose tool arguments fail validation raises `LLMOutputInvalid` and leaves exactly one new `llm_usage` row.
4. A reply with tool calls and empty text does not raise in `AnthropicProvider.chat()` (fake-client test).
5. `ruff format . && ruff check .` and `mypy` are clean.
6. Optional, honest live check (opt-in, same style as the existing live Claude test, skipped without `ANTHROPIC_API_KEY` and an opt-in flag): one real Haiku structured call returns a parsed object. Report the real output or say it was skipped.

## Out of scope
Tracing (story 02), application_id/agent columns (03), cap switch (04/05), tool-execution loops (agents do that later), streaming, langchain or langgraph usage.
