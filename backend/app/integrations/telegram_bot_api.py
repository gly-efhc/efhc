from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.core.config_core import get_settings

if TYPE_CHECKING:
    from aiogram import Bot

settings = get_settings()


@dataclass
class SubscriptionCheck:
    chat: str
    subscribed: bool


def _member_status(status: object) -> str:
    return str(getattr(status, "value", status)).lower()


class TelegramTaskBotNotAdminError(RuntimeError):
    (
        'Current bot cannot authoritatively check membership of the '
        'chat.'
    )


def _chat_id(chat: str) -> int | str:
    return int(chat) if chat.lstrip("-").isdigit() else chat


def _create_bot() -> Bot:
    from aiogram import Bot
    from aiogram.client.session.aiohttp import AiohttpSession

    token = str(getattr(settings, "BOT_TOKEN", "") or "")
    if not token:
        raise RuntimeError("BOT_TOKEN is not configured")
    return Bot(token=token, session=AiohttpSession(timeout=8))


async def _require_admin(
    bot: Bot, chat_id: int | str, bot_id: int
) -> None:
    bot_member = await bot.get_chat_member(chat_id, bot_id)
    if _member_status(bot_member.status) not in {
        "creator",
        "administrator",
    }:
        raise TelegramTaskBotNotAdminError(
            "Telegram task bot must be chat administrator"
        )


class TelegramAPI:
    (
        'Minimal Telegram API adapter for tasks checks.\n'
        '\n'
        '    Import-safe runtime adapter. Only authoritative Telegram '
        'responses can\n'
        '    establish membership; an unavailable transport never '
        'counts as success.\n'
        '    '
    )

    async def require_chat_administrator(
        self, *, chats: list[str]
    ) -> None:
        """Read-only verification for enabling a Telegram task."""
        bot = _create_bot()
        try:
            me = await bot.get_me()
            for chat in chats:
                await _require_admin(bot, _chat_id(chat), me.id)
        finally:
            await bot.session.close()

    async def batch_is_user_subscribed(
        self,
        *,
        tg_id: int,
        chats: list[str],
    ) -> list[SubscriptionCheck]:
        bot = _create_bot()
        results: list[SubscriptionCheck] = []
        try:
            me = await bot.get_me()
            for chat in chats:
                chat_id = _chat_id(chat)
                await _require_admin(bot, chat_id, me.id)
                member = await bot.get_chat_member(chat_id, tg_id)
                status = _member_status(member.status)
                subscribed = status in {
                    "creator",
                    "administrator",
                    "member",
                } or (
                    status == "restricted"
                    and getattr(member, "is_member", False) is True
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
