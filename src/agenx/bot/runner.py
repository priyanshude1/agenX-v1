"""Connects Telegram to handle_text(). The only file that imports aiogram.

Run it with:  python -m agenx.bot.runner

It uses "long polling": the bot keeps asking Telegram "any new messages?" over an outgoing
connection, so no public address is needed (a webhook would need one; that is for the deploy).
"""

import asyncio
import logging
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher, F
from aiogram.types import Message

from agenx.bot.logic import AttemptLimiter, handle_text
from agenx.config import get_settings
from agenx.db import dispose_engine, get_session
from agenx.logging import setup_logging

log = logging.getLogger(__name__)

SOMETHING_WENT_WRONG = "Something went wrong on my side. Please try again in a moment."


async def answer(chat_id: int, text: str, limiter: AttemptLimiter) -> str:
    """One message in, one reply out, with a fresh database session around it."""
    async with asynccontextmanager(get_session)() as session:
        return await handle_text(session, chat_id=chat_id, text=text, limiter=limiter)


def build_dispatcher(limiter: AttemptLimiter) -> Dispatcher:
    dp = Dispatcher()

    # Private chats only: if the bot were added to a group, the group's chat id would be
    # linked to one person's account and every member could use it.
    @dp.message(F.text, F.chat.type == "private")
    async def on_text(message: Message) -> None:
        try:
            reply = await answer(message.chat.id, message.text or "", limiter)
        except Exception:
            log.exception("bot: failed to handle a message")  # never echo internals to the chat
            reply = SOMETHING_WENT_WRONG
        await message.answer(reply)

    return dp


async def run() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    if settings.telegram_bot_token is None:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set (get one from @BotFather)")
    bot = Bot(settings.telegram_bot_token.get_secret_value())
    dp = build_dispatcher(AttemptLimiter())
    try:
        log.info("bot: started, polling Telegram")
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(run())
