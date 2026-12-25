"""Web side of Telegram linking: the signed-in user asks for a code, or removes the link.

The bot side (send /link CODE in the chat) lives in agenx.bot.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from agenx.api.auth import current_user_id
from agenx.telegram_link import CODE_TTL_MINUTES, create_link_code, unlink_telegram

router = APIRouter(prefix="/telegram", tags=["telegram"])

CurrentUser = Annotated[UUID, Depends(current_user_id)]


@router.post("/link-code")
async def new_link_code(user_id: CurrentUser) -> dict[str, str | int]:
    """A fresh one-time code for the signed-in user. Any earlier unused code stops working."""
    return {"code": await create_link_code(user_id), "expires_in_minutes": CODE_TTL_MINUTES}


@router.post("/unlink", status_code=204)
async def unlink(user_id: CurrentUser) -> Response:
    await unlink_telegram(user_id)
    return Response(status_code=204)
