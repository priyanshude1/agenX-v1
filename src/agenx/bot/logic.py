"""What the bot answers. Pure "text in, reply out": nothing here knows about Telegram.

The Telegram runner (next batch) only has to pass in (chat id, text) and send back the
returned string. Keeping the decisions here makes them testable without a Telegram account.
"""

import time
from collections import defaultdict, deque
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from agenx.telegram_link import redeem_link_code, unlink_telegram, user_for_chat

WELCOME = (
    "Hi! I'm agenX.\n"
    "To connect this chat to your account: sign in on the web dashboard, press "
    "'Link Telegram', then send me:\n/link YOUR-CODE"
)
NOT_LINKED = "This chat isn't linked to an account yet. Send /start to see how."
USAGE_LINK = "Send the code from the dashboard like this:\n/link K7QM-2XPA"
LINKED_OK = "Linked ✓ This chat is now connected to your account. Send /unlink to disconnect."
BAD_CODE = "That code didn't work. It may be wrong, already used, or older than 10 minutes."
TOO_MANY = "Too many wrong codes. Please wait a few minutes before trying again."
UNLINKED = "Unlinked. This chat is no longer connected to your account."
LINKED_IDLE = "You're linked, but I can't do anything with that yet. The modules are coming."


class AttemptLimiter:
    """Remembers recent wrong codes per chat and says when a chat should be refused.

    It lives in the bot process's memory, so a restart forgets it. That is fine for its
    job (slowing down guessing); the code's size and 10-minute life are the real defence.
    """

    def __init__(
        self,
        max_failures: int = 5,
        window_seconds: float = 600.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max = max_failures
        self._window = window_seconds
        self._clock = clock
        self._failures: defaultdict[int, deque[float]] = defaultdict(deque)

    def _forget_old(self, chat_id: int) -> deque[float]:
        times = self._failures[chat_id]
        while times and self._clock() - times[0] > self._window:
            times.popleft()
        if not times:
            self._failures.pop(chat_id, None)  # don't keep an empty entry per chat forever
        return times

    def blocked(self, chat_id: int) -> bool:
        return len(self._forget_old(chat_id)) >= self._max

    def record_failure(self, chat_id: int) -> None:
        self._forget_old(chat_id)
        self._failures[chat_id].append(self._clock())

    def reset(self, chat_id: int) -> None:
        self._failures.pop(chat_id, None)


async def handle_text(
    session: AsyncSession, *, chat_id: int, text: str, limiter: AttemptLimiter
) -> str:
    """The reply for one incoming message. `session` is anonymous: we don't know the user yet."""
    command, _, argument = text.strip().partition(" ")
    command = command.split("@")[0].lower()  # "/link@agenx_bot" in group chats

    if command in ("/start", "/help"):
        return WELCOME
    if command == "/link":
        return await _link(session, chat_id, argument, limiter)

    user_id = await user_for_chat(session, chat_id=chat_id)
    if user_id is None:
        return NOT_LINKED
    if command == "/unlink":
        await unlink_telegram(user_id)
        return UNLINKED
    return LINKED_IDLE


async def _link(session: AsyncSession, chat_id: int, argument: str, limiter: AttemptLimiter) -> str:
    if not argument.strip():
        return USAGE_LINK
    if limiter.blocked(chat_id):
        return TOO_MANY  # refused before touching the database
    user_id = await redeem_link_code(session, code=argument, chat_id=chat_id)
    if user_id is None:
        limiter.record_failure(chat_id)
        return BAD_CODE
    limiter.reset(chat_id)
    return LINKED_OK
