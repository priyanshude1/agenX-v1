# 09 Worker context and Telegram push with Yes/No buttons

Status: todo
Stage: 1.5 (bridge). Depends on: 01, 02 (flush), 05 (build_llm_wrapper settings).

## Goal
Let background jobs (arq worker) send a Telegram message to a user, optionally with inline buttons, and give the worker a shared context (settings, model wrapper, bot) that is closed cleanly at shutdown. Nothing decides what to send yet; this is the pipe.

## Requirement IDs
FR-23/FR-24 style alerts (shortlist and notifications go to Telegram), FR-65 groundwork (buttons are used by story 11). Platform spec stage 3 note: workers need a push path.

## Context
- `src/agenx/worker/main.py` today: `startup(ctx)` only sets up logging; `WorkerSettings` has functions `[ping]`, a heartbeat cron and no shutdown. arq passes a `ctx` dict to every job.
- Extend `startup` to put `settings`, `llm` (from `build_llm_wrapper`) and `bot` (aiogram `Bot`) in `ctx`. Each is created only if its secret exists (`ANTHROPIC_API_KEY`, `TELEGRAM_BOT_TOKEN`); otherwise store `None` so the existing worker test (`ping`, heartbeat) and CI, which have no keys, still pass. Jobs that need one must fail clearly if it is None.
- Add `on_shutdown(ctx)`: `await llm.flush()` (story 02), close `bot.session`, `dispose_engine()` from `agenx.db`.
- New `src/agenx/bot/notify.py` (aiogram is imported only in bot code, as `runner.py` does today): `async send_message(bot, chat_id, text, buttons=None)` where `buttons` is a list of rows of `(label, callback_data)`; builds an `InlineKeyboardMarkup`. It validates callback data is at most 64 bytes (Telegram limit) and raises before sending otherwise. A second helper `async notify_user(bot, session, user_id, text, buttons=None) -> bool` looks up the user's linked chat and returns False (does not raise) when the user has no linked chat. Look at `src/agenx/telegram_link.py` for how chats map to users (`user_for_chat` goes chat to user; you need the reverse lookup, add a small query in `notify.py` using `user_session`, since `telegram_links` is under RLS and the user can read their own row).
- Private chats only: only ever send to the chat id linked to that user.
- A fake bot class in tests records calls; no network.

## Files to touch (3)
1. `tests/test_notify.py` (new; may also extend `tests/test_worker.py` for startup/shutdown, but keep to one new test file plus small additions)
2. `src/agenx/bot/notify.py` (new)
3. `src/agenx/worker/main.py`

## Tests first
- `send_message` with buttons passes a keyboard with the right labels and callback data to a fake bot; without buttons passes no keyboard.
- Callback data over 64 bytes raises before any send.
- `notify_user` for a linked user sends to that user's chat; for an unlinked user returns False and sends nothing; a second user's chat is never used.
- `startup` with no API keys leaves `ctx["llm"]` and `ctx["bot"]` None and does not raise; `on_shutdown` on such a ctx does not raise.
- `on_shutdown` with fake llm and bot calls `flush`, closes the bot session.
- Existing worker tests (ping, heartbeat) still pass.

## Acceptance criteria
1. `pytest tests/test_notify.py tests/test_worker.py -q` passes.
2. Full `pytest -q`, `ruff`, `mypy` clean.
3. Live check, done with the user (report honestly or say skipped): with `docker compose up -d --build bot` NOT polling at the same time as a throwaway script is fine because sending does not poll; send one message with Yes/No buttons to the user's linked chat and confirm it arrives with two buttons. Pressing them does nothing yet (story 11).

## Out of scope
Handling button presses and approvals (10, 11), what messages jobs send, the shortlist logic, scheduling, Gmail, retry of failed sends.
