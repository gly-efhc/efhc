"""Telegram Bot (aiogram v3).

WebHook: POST /api/tg/webhook (см. routes/system_routes.py).

Инварианты:
- Денежных операций в bot-слое нет.
- Вход в WebApp не требует подписки на канал.
- Идемпотентность update_id: tg_updates_log.update_id UNIQUE.
"""

from __future__ import annotations

from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import Update
from app.bot.handlers.daily_report_handlers import (
    register_daily_report_callback,
)
from app.bot.handlers.start_handlers import router as start_router
from app.bot.middlewares import (
    DBSessionMiddleware,
    UpdateIdempotencyMiddleware,
)
from app.core.config_core import get_settings
from app.core.logging_core import get_logger
from sqlalchemy.ext.asyncio import AsyncSession

register_daily_report_callback()

logger = get_logger(__name__)
settings = get_settings()

_bot: Bot | None = None
_dp: Dispatcher | None = None


def get_bot() -> Bot:
    """Ленивая инициализация Bot."""
    global _bot
    if _bot is None:
        token = getattr(settings, "BOT_TOKEN", None)
        if not token:
            msg = (
                "BOT_TOKEN is not configured "
                "(TELEGRAM_BOT_TOKEN/BOT_TOKEN)."
            )
            raise RuntimeError(msg)
        _bot = Bot(
            token=token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
    return _bot


def get_dispatcher() -> Dispatcher:
    """Ленивая инициализация Dispatcher и роутеров."""
    global _dp
    if _dp is None:
        dp = Dispatcher()
        dp.update.middleware(DBSessionMiddleware())
        dp.update.middleware(UpdateIdempotencyMiddleware())
        dp.include_router(start_router)

        _dp = dp
    return _dp


async def process_update(
    db: AsyncSession,
    payload: dict[str, Any],
) -> None:
    """Единая точка входа для FastAPI webhook."""
    try:
        bot = get_bot()
        dp = get_dispatcher()

        update = Update.model_validate(payload)
        # db прокидывается в handlers: любой handler может принять db.
        # AsyncSession
        await dp.feed_update(bot, update, db=db)
    except Exception as e:
        logger.exception("Telegram update processing error: %s", e)
        raise

