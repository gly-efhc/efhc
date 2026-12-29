(
    "Authenticated interaction with the owner's most recent confirmed "
    'summary.'
)

from __future__ import annotations

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message
from app.bot.daily_report import (
    daily_report_keyboard,
    decode_daily_callback,
    render_daily_caption,
)
from app.bot.handlers.start_handlers import cmd_referral_invite, router
from app.bot.keyboards import _webapp_url
from app.services.daily_report_interaction_service import (
    resolve_daily_interaction,
)


async def handle_daily_report_callback(query: CallbackQuery) -> None:
    message = query.message
    ref = decode_daily_callback(query.data)
    if (
        ref is None
        or not isinstance(message, Message)
        or message.chat.type != "private"
        or message.chat.id != query.from_user.id
        or message.message_id <= 0
        or (
            ref.message_id is not None
            and ref.message_id != message.message_id
        )
    ):
        await query.answer()
        return
    result = await resolve_daily_interaction(
        telegram_id=query.from_user.id,
        chat_id=message.chat.id,
        message_id=message.message_id,
        ref=ref,
    )
    if result is not None and result.invite:
        # Account-bound invitation uses the same synchronized app
        # language.
        await cmd_referral_invite(query)
        return
    await query.answer()
    if result is None or result.facts is None:
        return
    caption = render_daily_caption(
        result.facts, language=result.language, view=result.view
    )
    keyboard = daily_report_keyboard(
        language=result.language,
        period_end=ref.period_end,
        enabled=result.enabled,
        revision=result.revision,
        app_url=_webapp_url("/"),
        view=result.view,
        message_id=message.message_id,
    )
    try:
        await message.edit_caption(
            caption=caption, reply_markup=keyboard, parse_mode=None
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


def register_daily_report_callback() -> None:
    """Attach only the report callback to the existing entry router."""
    router.callback_query.register(
        handle_daily_report_callback, F.data.startswith("efhc:daily:1:")
    )
