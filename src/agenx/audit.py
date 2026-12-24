"""Write one line to the audit log.

record_audit() takes the caller's open session instead of opening its own. That
is deliberate: the audit row joins the caller's transaction, so the action and its
record are saved together or discarded together.

Put small facts in `details` (ids, channel names). Never message bodies or secrets.
"""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

INSERT_AUDIT = text(
    "INSERT INTO audit_log (user_id, action, target, details, trace_id) "
    "VALUES (:user_id, :action, :target, CAST(:details AS jsonb), :trace_id)"
)


async def record_audit(
    session: AsyncSession,
    *,
    user_id: UUID,
    action: str,
    target: str | None = None,
    details: dict[str, Any] | None = None,
    trace_id: str | None = None,
) -> None:
    await session.execute(
        INSERT_AUDIT,
        {
            "user_id": user_id,
            "action": action,
            "target": target,
            "details": json.dumps(details or {}),
            "trace_id": trace_id,
        },
    )
