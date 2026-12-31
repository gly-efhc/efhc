# backend/app/bot/handlers/start_handlers.py
# ======================================================================
# Назначение кода:
# /start и базовая навигация Telegram-бота EFHC Bot (aiogram v3).
#
# Канон/инварианты:
# • Бот-слой не делает денег.
# • /start делает read-through регистрацию пользователя (users) и
#   выдаёт меню WebApp.
# • Реферальный параметр допускается, но учёт рефералов ведёт backend.
# ======================================================================

from __future__ import annotations

import contextlib
from urllib.parse import urljoin

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultUnion,
    Message,
)
from app.bot.daily_report import DAILY_REPORT_ANIMATION
from app.bot.keyboards import kb_faq_entry, kb_start_entry
from app.bot.referral_invites import (
    INVITE_CALLBACK,
    INVITE_QUERY,
    account_required_text,
    inline_invitation,
    invite_caption,
    invite_keyboard,
    invite_locale,
    owner_invite_details,
    referral_entry_button,
)
from app.core.config_core import get_settings
from app.core.logging_core import get_logger
from app.identity.telegram_profile import TelegramProfileFields
from app.identity.telegram_referral_invite import (
    ReferralInviteUnavailable,
    _web_root,
)
from app.services.referral_service import (
    onboard_user_at_first_creation_in_transaction,
)
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
router = Router()


def _extract_start_payload(message: Message) -> str | None:
    text = getattr(message, "text", None)
    if not isinstance(text, str):
        return None
    parts = text.strip().split(maxsplit=1)
    if len(parts) < 2:
        return None
    payload = parts[1].strip()
    return payload or None


_MEDIA_PATH = "assets/referral-invite/efhc-daily-earth.mp4"
_MEDIA_REJECTIONS = (
    "failed to get http url content",
    "wrong type of the web page content",
    "wrong file identifier/http url specified",
)


def _start_animation_source() -> str | FSInputFile:
    """Use the working HTTPS media route only in RELEASE."""
    if get_settings().env_normalized == "prod":
        try:
            return urljoin(_web_root(), _MEDIA_PATH)
        except ReferralInviteUnavailable:
            logger.warning("Start animation HTTPS root unavailable")
    return FSInputFile(DAILY_REPORT_ANIMATION)


async def _send_start_animation(
    message: Message, reply_markup: InlineKeyboardMarkup,
) -> None:
    source = _start_animation_source()
    try:
        await message.answer_animation(
            animation=source,
            duration=6,
            width=1200,
            height=628,
            reply_markup=reply_markup,
        )
    except TelegramBadRequest as exc:
        # Only an explicit media rejection is safe to retry. An
        # ambiguous transport outcome must not send a second message.
        if not isinstance(source, str) or not any(
            reason in exc.message.casefold()
            for reason in _MEDIA_REJECTIONS
        ):
            raise
        logger.warning("Start animation HTTPS media rejected")
        await message.answer_animation(
            animation=FSInputFile(DAILY_REPORT_ANIMATION),
            duration=6,
            width=1200,
            height=628,
            reply_markup=reply_markup,
        )


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    db: AsyncSession,
) -> None:
    """/start — регистрация пользователя и показ меню."""
    if not message.from_user:
        return

    sender = message.from_user
    tg_id = int(sender.id)

    # Existing and new verified owners can receive the first valid
    # immutable
    # link. Invalid referral data never prevents ordinary entry.
    chat = getattr(message, "chat", None)
    private_sender_chat = (
        getattr(chat, "type", None) == "private"
        and getattr(chat, "id", None) == tg_id
    )
    payload = (
        _extract_start_payload(message) if private_sender_chat else None
    )
    telegram_profile = TelegramProfileFields.from_verified(
        {
            "username": sender.username,
            "first_name": getattr(sender, "first_name", None),
            "last_name": getattr(sender, "last_name", None),
        }
    )
    username = telegram_profile.display_name
    # Missing social name defers only genuinely new account creation; an
    # existing verified owner can still attach. Forward only the valid
    # deferred referral and never send the invitee a separate result.
    deferred_referral = None
    try:
        if username is not None:
            await onboard_user_at_first_creation_in_transaction(
                db,
                tg_id=tg_id,
                username=username,
                start_param=payload,
                telegram_profile=telegram_profile,
            )
        else:
            result = (
                await onboard_user_at_first_creation_in_transaction(
                    db,
                    tg_id=tg_id,
                    start_param=payload,
                    allow_registration=False,
                    telegram_profile=telegram_profile,
                )
            )
            if result.reason == "registration_deferred_with_referral":
                deferred_referral = payload
    except Exception:
        logger.exception("user onboarding failed")
        raise

    entry = kb_start_entry(referral_start_param=deferred_referral)
    if entry.inline_keyboard and private_sender_chat:
        locale = invite_locale(getattr(sender, "language_code", None))
        entry.inline_keyboard.append([referral_entry_button(locale)])
    # Same OWNER-approved MP4, same entry/referral buttons.
    # Only RELEASE entry media delivery changes.
    await _send_start_animation(message, entry)


@router.message(Command("faq"))
async def cmd_faq(message: Message) -> None:
    """/faq — direct WebApp FAQ entry."""
    await message.answer(
        "FAQ",
        reply_markup=kb_faq_entry(),
    )


@router.callback_query(F.data == INVITE_CALLBACK)
async def cmd_referral_invite(query: CallbackQuery) -> None:
    (
        "Generate a forwardable card only upon the account owner's "
        'request.'
    )
    message = query.message
    if (
        not isinstance(message, Message)
        or message.chat.type != "private"
        or message.chat.id != query.from_user.id
    ):
        await query.answer()
        return
    await query.answer()
    link, locale = await owner_invite_details(
        query.from_user.id, query.from_user.language_code
    )
    if link is None:
        await message.answer(account_required_text(locale))
        return
    # Read Telegram's current inline capability only on explicit user
    # demand.
    # Manual forwarding remains available if inline mode is not yet
    # enabled.
    allow_share = False
    if query.bot is not None:
        try:
            allow_share = bool(
                (await query.bot.get_me()).supports_inline_queries
            )
        except Exception:
            logger.warning(
                "Telegram inline capability unavailable; use forwarding"
            )
    await message.answer_animation(
        animation=FSInputFile(DAILY_REPORT_ANIMATION),
        caption=invite_caption(locale, link),
        reply_markup=invite_keyboard(
            locale, link, allow_share=allow_share
        ),
        parse_mode=None,
        protect_content=False,
    )


@router.inline_query(F.query.in_({INVITE_QUERY, ""}))
async def cmd_inline_invite(query: InlineQuery) -> None:
    (
        "Return only the requesting Telegram subject's card, never a "
        'shared cache.'
    )
    link, locale = await owner_invite_details(
        query.from_user.id, query.from_user.language_code
    )
    results: list[InlineQueryResultUnion] = []
    if link is not None:
        with contextlib.suppress(ReferralInviteUnavailable):
            results.append(inline_invitation(locale, link))
    await query.answer(results=results, cache_time=0, is_personal=True)
