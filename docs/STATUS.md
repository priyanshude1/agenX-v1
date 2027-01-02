# Project status

Last updated: 2026-12-26. Update this file at the end of every working session (what is done, what is next).

## Stage progress (stage numbers from `specs/platform-build-spec.md` section 13)

| Stage | State |
| --- | --- |
| 0. Skeleton | Done, CI green |
| 1. Core | **Done.** All code committed and CI green (2026-12-26). Includes encrypted `oauth_tokens` and optional LangSmith tracing (migration 0007). Local run: 109 passed, 1 skipped (opt-in live Claude test), ruff and mypy clean. Remaining gate: the user's own written explanation of stage 1, which Claude corrects |
| 1.5 Bridge (job module prerequisites) | **In progress.** Stories in `docs/stories/` (01 to 11). Story 01 done (2026-12-26): `LLMWrapper.chat()` with messages, tools, structured output; `AnthropicProvider.chat()`. Story 02 done (2027-01-02): `TracedProvider.chat()`/`flush()`, trace id stored in `llm_usage.trace_id`, tags with hashed user id. Story 03 done (2027-01-02): migration 0008 adds `application_id` and `agent` to `llm_usage`; `call()` and `chat()` record both. Story 04 done (2027-01-02): `LLMWrapper(..., caps_enforced=True)` keyword; when False the cap queries are skipped, usage is still recorded, one INFO log per wrapper. Story 05 done (2027-01-02): `CAPS_ENABLED` setting (default true), wired into `build_llm_wrapper`; `Settings()` refuses `ENVIRONMENT=production` with caps off. To run dev with caps off, set `CAPS_ENABLED=false` in `.env`. Story 06 done (2027-01-02): `pydantic`, `langchain-core`, `langgraph`, `pgvector` declared and locked (11 new packages, all from PyPI with hashes); importing them does not switch tracing on. Next: story 07 (embedder, needs `GEMINI_API_KEY`) |
| 2. Expenses | Not started |
| 3. Capture and Gmail | Not started |
| 4. Deploy | Not started |
| 5. Study | Not started |
| 6. Job manager v2 | Not started. Requirements are written: `specs/job-manager-requirements.md` |
| 7. Quality and write-up | Not started |

### What stage 1 contains
Google sign-in, users with row-level security and a limited DB login, the usage wrapper with daily and monthly caps and the Anthropic provider, audit log, Telegram linking (verified live with a real bot), encrypted OAuth token storage, optional LangSmith tracing.

## Next steps, in order

1. **Close stage 1** (code is committed and CI is green; only the explanation gate is left).
   - The user may be creating a LangSmith "Tracing Only" key and putting `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` in `.env`. No trace appears until some module calls `build_llm_wrapper` (stage 2 or later). An opt-in live trace smoke test was offered, and the user has not answered.
   - The user's real account was wiped earlier by a test-isolation bug (now fixed). They must sign in again at `/auth/login`, then get a code from `/docs` (`POST /telegram/link-code`) and send `/link CODE` to the bot.
   - The user writes their own explanation of stage 1 (RLS and limited login, usage wrapper and caps, audit log, Google sign-in, Telegram linking, encrypted tokens, tracing). Claude corrects it.
2. **Build order after stage 1.** The user said the **job application manager is the next module directly after stage 1**. That reorders the spec (stage 6 before stage 2). The job module needs the core, a facts index/RAG, Gmail read-only and Telegram, so first agree a plan with the user:
   - Which parts of stages 2 to 4 the job module needs first (Gmail OAuth read-only scope, Telegram alerts, a worker schedule, embeddings/pgvector, a minimal dashboard).
   - Whether deploy (stage 4) still comes before or after it.
   Do not assume. Propose a short ordered plan and ask once.
3. **Start the job module** from `specs/job-manager-requirements.md`, tests and eval sets first (FR-7), at most 3 code files per batch. Suggested first slice: data model + RLS migrations (postings shared, everything else per user), then one source adapter (Arbeitnow, the simplest) with dedupe, then the scorer.

## Known conflicts to resolve with the user when the job module starts

The requirements doc (written 2026-12-26) is newer and wins over platform spec section 7, but these need an explicit decision:

- **Approval step:** the platform spec sends top picks to Telegram for approve/skip/snooze before drafting. The requirements say no shortlist or approval, auto-draft above a threshold.
- **Currency of caps:** the platform has USD caps ($0.50 per user per day, $8 per month globally, built into `llm_usage`). The job requirements want per-user daily **euro** caps plus a per-application ceiling. Needs a decision: convert, or keep USD and show euros.
- **Per-application cost:** `llm_usage` has no application id. FR-28 and FR-61 need cost per application and per agent, so it needs a column or a run-context field.
- **Users:** the requirements assume a small, configurable number of invited users with a maximum user count (FR-60). The platform currently has open sign-up with no allowlist. A max-users setting is needed before sharing.
- **Telegram:** the platform bot has only `/start`, `/help`, `/link`, `/unlink`. The job module adds `/status`, `/applied`, alert messages, and an Undo button, which needs callback handling.
- **Gmail scope:** the requirements want read-only for tracking and a separate grant for sending. Google Testing mode expires refresh tokens after 7 days for unverified apps.
- **Reply drafting and sending** (FR-41, FR-59) is marked Should/Later. FR-65 (approval records bound to a payload hash) is Must for any side effect and belongs in the shared core.
- **Open items** listed at the end of the requirements (default schedule, default cap, max users, regenerate profile on fact change, dedupe threshold, packet retention) need user answers.

## Known gaps and deferred items (from stage 1)

- Tracing has never run against real LangSmith. Only what would be sent is tested.
- `build_llm_wrapper` and `oauth_tokens` are not called by anything yet. The trace client is not flushed at shutdown.
- `llm_usage.trace_id` and `audit_log.trace_id` exist but are never filled.
- The api and worker containers still get the owner `DATABASE_URL`. Switch them to the `agenx_app` login in stage 4.
- The cap check can overshoot under concurrent calls.
- Session cookies cannot be revoked individually. `POST /auth/logout` has no CSRF token.
- ~~The wrapper takes a single `prompt: str`~~ Fixed by story 01 (`chat()`). Still unverified against the real API: a forced tool call (the provider omits the `effort` setting for it on an assumption). Story 02 taught `TracedProvider` about `chat()`. No real trace has been sent to LangSmith yet (`LANGSMITH_TRACING=false` in `.env`); tests use a fake session.
- The `LANGSMITH_API_KEY` env-leak in `test_switching_tracing_on_without_a_key_is_a_clear_error` is fixed (story 02). Similar leaks remain: tests assuming `LANGSMITH_SEND_CONTENT` / `LANGSMITH_TRACING` are unset fail if those are exported as true. Optional hardening: pass them explicitly in those tests.
- Story 02 deviation: `TracedProvider.accepts_trace_meta = True` flag instead of a shared `trace_meta` interface argument (`anthropic_provider.py` untouched to stay at 3 files).
- The user must back up `TOKEN_ENCRYPTION_KEY`, or stored tokens become unreadable.
- The dev stack must be started with both compose files, and `postgres-test` must be running for tests (it stops after a reboot).
- Add a CI check that forbids importing `anthropic` outside `src/agenx/llm/`.
- CI actions show Node 20 deprecation warnings.
- Revisit open sign-up before deploy or sharing.
