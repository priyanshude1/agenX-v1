# 11 Telegram button callbacks (deterministic, no model)

Status: todo
Stage: 1.5 (bridge). Depends on: 09 (buttons can be sent), 10 (approvals).

## Goal
When the user presses Yes or No on a pushed message, the bot records the decision in the `approvals` table, edits the message to show the outcome, and answers the button press. All of it is ordinary code: no model call.

## Requirement IDs
FR-65 (approval for the shortlist Yes/No, bound to payload hash via story 10), FR-63 (RLS keeps users apart). Job spec shortlist flow (only Yes triggers drafting; the trigger itself is built in the job module).

## Context
- Callback data format: `ap:<approval_id>:y` or `ap:<approval_id>:n` (short, under Telegram's 64-byte limit). Story 09's `send_message` already accepts `(label, callback_data)` buttons; add a tiny builder `approval_buttons(approval_id)` in `bot/logic.py`.
- Pure decision logic in `src/agenx/bot/logic.py` (the file that already holds "text in, reply out" with no Telegram knowledge): `handle_callback(session, *, chat_id, data) -> CallbackReply` where `CallbackReply` has `answer_text` (the small toast) and `new_message_text | None`. Steps: parse data strictly (anything else gives a harmless "unknown button"); `user_for_chat(session, chat_id=...)` from `agenx.telegram_link` (unlinked chats are refused); `approvals.decide(user_id, id, approve)`; map the result to text (recorded, already decided, expired, not found).
- Wiring in `src/agenx/bot/runner.py` (the only file that imports aiogram): a `callback_query` handler registered next to `on_text`, restricted to private chats (same rule as messages), which calls `handle_callback`, then `callback.answer(...)` and edits the message text and removes the keyboard so it cannot be pressed twice. Exceptions are logged, the user sees the generic `SOMETHING_WENT_WRONG`, internals never echoed.
- Chat id comes from the callback's message chat, never from the callback data.
- Existing `tests/test_bot_logic.py` shows how logic is tested without Telegram; follow it.
- Downstream (not here): the job module's shortlist job calls `approvals.create_approval` then `notify_user` with `approval_buttons`; the drafting job calls `require_approved` before running.

## Files to touch (3)
1. `tests/test_bot_callbacks.py` (new; logic tests plus a dispatcher-level test with fake aiogram objects if practical, else logic only and say so)
2. `src/agenx/bot/logic.py`
3. `src/agenx/bot/runner.py`

## Tests first
- Yes from the linked chat records `approved`; No records `rejected`.
- Second press of any button on the same approval returns the "already decided" text and changes nothing.
- A chat linked to user B pressing a button for user A's approval id gets "not found" and A's row is untouched.
- Unlinked chat is refused; malformed data (`ap:abc:y`, `ap:1:x`, `zzz`, over-long) is rejected without touching the database.
- Expired approval gives the expired text.
- No model call: the test builds no LLM wrapper and no provider; assert the logic function takes no wrapper argument.
- Dispatcher builds with the new handler registered and group chats are ignored (assert the private-chat filter like the existing message handler test, if one exists).

## Acceptance criteria
1. `pytest tests/test_bot_callbacks.py tests/test_bot_logic.py -q` passes.
2. Full `pytest -q`, `ruff`, `mypy` clean.
3. Live check with the user (report honestly or say skipped): stop any other bot process, `docker compose up -d --build bot`, send a message with Yes/No from a throwaway script using story 09 plus story 10 helpers, press Yes, confirm the message updates and the `approvals` row shows `approved`; press again and see "already decided".

## Out of scope
Gmail connect (not in 1.5; it is built just before mail tracking in the job module), what a Yes triggers, Undo and snooze buttons, `/status` and `/applied` commands, webhook mode, rate limiting of callbacks.
