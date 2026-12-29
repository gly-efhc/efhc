from __future__ import annotations

from dataclasses import dataclass

from app.core.config_core import get_settings
from app.core.logging_core import get_logger

logger = get_logger(__name__)
settings = get_settings()


@dataclass
class SubscriptionCheck:
    chat: str
    subscribed: bool


def _member_status(status: object) -> str:
    return str(getattr(status, "value", status)).lower()


class TelegramAPI:
    """Minimal Telegram API adapter for tasks checks.

    Import-safe runtime adapter. In degraded environments it logs and
    returns a conservative result only when explicitly used.
    """

    async def batch_is_user_subscribed(
        self,
        *,
        tg_id: int,
        chats: list[str],
    ) -> list[SubscriptionCheck]:
        try:
            from aiogram import Bot
            from aiogram.client.session.aiohttp import AiohttpSession
        except Exception as err:
            logger.warning(
                "TelegramAPI import unavailable recipient=<redacted>: %s",
                err,
            )
            raise

        token = str(getattr(settings, "BOT_TOKEN", "") or "")
        if not token:
            raise RuntimeError("BOT_TOKEN is not configured")

        bot = Bot(token=token, session=AiohttpSession(timeout=8))
        results: list[SubscriptionCheck] = []
        try:
            me = await bot.get_me()
            for chat in chats:
                chat_id: int | str = int(chat) if chat.lstrip("-").isdigit() else chat
                bot_member = await bot.get_chat_member(chat_id, me.id)
                if _member_status(bot_member.status) not in {"creator", "administrator"}:
                    raise RuntimeError("Telegram task bot must be chat administrator")
                member = await bot.get_chat_member(chat_id, tg_id)
                status = _member_status(member.status)
                subscribed = status in {"creator", "administrator", "member"} or (
                    status == "restricted" and getattr(member, "is_member", False) is True
                )
                results.append(
                    SubscriptionCheck(
                        chat=str(chat),
                        subscribed=subscribed,
                    )
                )
            return results
        finally:
            await bot.session.close()
