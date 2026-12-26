# agenX: instructions for Claude Code

A multi-user personal AI platform (expenses, capture + Gmail, study helper, job manager) behind one Telegram bot and one web dashboard, on one small VM with Docker Compose. It is a public repository.

## Read these first, in this order

1. `docs/STATUS.md`: where the project is right now and exactly what to do next. **Start here.**
2. `docs/specs/platform-build-spec.md`: the whole platform design, stage plan (section 13) and risks (section 14).
3. `docs/specs/job-manager-requirements.md`: the detailed requirements (FR-1 to FR-69) for the job module (stage 6). It **overrides** section 7 of the platform spec where the two differ (see "Known conflicts" in STATUS.md).

Do not ask the user to re-explain any of this. If something is unclear, check these files and the code first.

## How to work with this user (standing rules)

- **Stage by stage.** Follow the stage order in the spec. Do not start a stage until the user says so.
- **At most 3 code files per batch.** The user reads and understands each batch before the next. Never build a whole stage in one shot. Pure deletions or mechanical moves can exceed this if you say so.
- **Tests first**, then the implementation.
- **Explain as you go** in simple, concrete terms. Assume no prior Docker, Caddy, FastAPI or async knowledge. Use analogies, small snippets, and traces with real rows. For important concepts give what, why and how. Skip trivia (gitignore, env basics).
- After each stage the user writes their own explanation and you correct it. That is the stage exit gate. Record it in `docs/learnings.md` (paraphrased understanding, then the corrections, no nitpicks, short) and add a section per stage.
- **The user commits and pushes themselves** and reports "CI passed". Never commit or push unless asked.
- Before claiming something works, run it and report real output. Report failures and skipped steps honestly.

## Agent workflow (BMAD style)

The main session orchestrates. Subagents live in `.claude/agents/`, commands in `.claude/skills/`. All standing rules above and security rules below apply to every subagent.

- **What and how:** the specs in `docs/specs/` are the requirements and the architecture. There is no separate `docs/prd.md` or `docs/architecture.md`. New features get their own file in `docs/specs/` through `/spec`.
- **Work queue:** `docs/stories/`, written only for a stage the user has told you to start. One story = one batch: at most 3 code files (tests count).
- **Loop:** `/build-story` runs developer then tester on one story, then stops so the user can read it. Never chain stories.
- **Developer:** writes the tests first, then the implementation.
- **Tester:** does not add or edit files in the repo; throwaway checks go in the system temp folder. Missing tests are reported as a FAIL for the developer to fix.
- **Done:** every acceptance criterion proven by running it, and the quality bar under Commands is clean.
- **After a PASS:** the main session updates the story status and `docs/STATUS.md`, explains the batch to the user, and leaves commit and push to them.
- **Unclear or contradictory spec:** stop and ask. Do not invent features.

## Security rules (non-negotiable)

- Never ask for, print or log secrets. Secrets live in `.env` (gitignored). Tell the user not to paste keys into chat. When inspecting `.env`, print key names and value lengths only.
- Never put the user's personal details (name, email, real CV facts, letters, prompts) in the repo or in requests to outside services. Real facts live in private config. The repo ships only mechanism plus synthetic examples.
- gitleaks runs in CI.

## Commands

The user's terminal has `.venv` activated, so give them bare commands (`pytest`, `ruff check .`). Your own Bash tool needs `.venv/Scripts/python.exe -m pytest|ruff|mypy`.

```
docker compose -f compose.yml -f compose.dev.yml up -d postgres redis postgres-test   # dev stack (use BOTH -f files)
pytest -q                          # needs postgres-test running (throwaway DB on port 5433)
ruff format . && ruff check . && mypy
docker compose up -d --build bot   # run the Telegram bot (only one process may poll a token)
python -m uv lock                  # outside the venv; uv is not inside it
```

Quality bar before saying "done": `ruff format`, `ruff check`, `mypy` (strict, src only) and `pytest` all clean.

## Architecture rules already decided

- Stack: Python 3.12, FastAPI, SQLAlchemy 2 async + asyncpg, Alembic, arq + Redis, Postgres 17 + pgvector, Caddy, aiogram 3, LangChain/LangGraph/LangSmith for agents, uv, ruff, mypy strict, pytest (asyncio auto mode).
- **Row-level security on every per-user table.** Pattern: limited login `agenx_app`, ENABLE + FORCE RLS, policy `user_id = NULLIF(current_setting('app.user_id', true), '')::uuid`, identity set per transaction by `user_session(user_id)`. Owner gets an `owner_all` policy. See migrations 0002 to 0007 for the exact shape and copy it for new tables.
- **All model calls go through `LLMWrapper`** (`src/agenx/llm/wrapper.py`). It checks the daily and monthly caps before the call and records usage after. Never import `anthropic` outside `src/agenx/llm/`.
- Models: Haiku by default, Sonnet only where a spec says so. Caps: $0.50 per user per day, $8 per month globally (the job spec wants euro-based caps, see STATUS.md).
- OAuth refresh tokens are stored encrypted (`src/agenx/oauth_tokens.py`, Fernet, bound to user and provider).
- Tracing (LangSmith) is optional and sends no prompt or answer text unless `LANGSMITH_SEND_CONTENT=true`.
- Tests use a separate throwaway Postgres on port 5433, forced in `tests/conftest.py`. One test runs `alembic downgrade base`, so never point tests at the dev database.
- Agents decide, tools execute. Tools never call a model. Page, mail and posting text is untrusted data.
- Open Google sign-up with no email allowlist is a deliberate temporary decision. Revisit before deploy (stage 4) or before inviting anyone.

## Layout

`src/agenx/{api,worker,bot,llm}`, shared core in `src/agenx/*.py`, `migrations/versions`, `tests/`, `infra/caddy`, `docs/`.
