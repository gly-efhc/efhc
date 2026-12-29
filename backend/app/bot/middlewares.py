"""Aiogram v3 middlewares for EFHC Bot.

Invariants:
- Bot layer does not perform monetary operations.
- Webhook mode is required for serverless.
- Telegram retries must not duplicate side effects.

Stability:
- If tg_updates_log is missing, do not break bot processing.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from app.core.logging_core import get_logger
from app.services.bot_account_service import record_update_receipt
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

HandlerFn = Callable[
    [TelegramObject, dict[str, Any]],
    Awaitable[Any],
]


class DBSessionMiddleware(BaseMiddleware):
    """Expose AsyncSession passed from webhook via data['db']."""

    async def __call__(
        self,
        handler: HandlerFn,
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        # db is injected into dp.feed_update(..., db=db).
        return await handler(event, data)


class UpdateIdempotencyMiddleware(BaseMiddleware):
    """Best-effort idempotency based on Telegram update_id."""

    async def __call__(
        self,
        handler: HandlerFn,
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        update = data.get("event_update")
        update_id = getattr(update, "update_id", None)
        if update_id is None:
            return await handler(event, data)

        db: AsyncSession | None = data.get("db")
        if db is None:
            return await handler(event, data)

        try:
            await record_update_receipt(
                db,
                update_id=int(update_id),
                received_at=datetime.now(UTC),
            )
            # flush is optional.
            # Transaction commit is owned by explicit service logic
            # or by the webhook/route boundary.
        except Exception as exc:
            # Table may be missing on early deployments.
            logger.debug(
                "tg_updates_log insert skipped: %s",
                exc,
                exc_info=True,
            )

        return await handler(event, data)
