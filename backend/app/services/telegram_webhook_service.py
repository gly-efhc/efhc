(
    'Transaction-owning application use case; HTTP verification stays '
    'outside.'
)

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from app.core.logging_core import get_logger
from app.deps import ExternalEventDedupeUnavailable
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger("efhc.routes.system")


class TelegramWebhookUnavailable(RuntimeError):
    pass


async def process_verified_update(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    register_event: Callable[[], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    from app.bot.bot import process_update

    try:
        ext = await register_event()
        if ext.get("is_duplicate"):
            await db.rollback()
            return {"status": "ok", "dedupe": True}

        await process_update(db=db, payload=payload)
        await db.commit()
        return {"status": "ok"}
    except ExternalEventDedupeUnavailable as exc:
        await db.rollback()
        raise TelegramWebhookUnavailable(
            "WEBHOOK_DEDUPE_UNAVAILABLE"
        ) from exc
    except HTTPException:
        await db.rollback()
        raise
    except BaseException:
        await db.rollback()
        logger.exception("telegram webhook processing failed")
        raise
