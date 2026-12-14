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

from pathlib import Path

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import FSInputFile, Message
from app.bot.keyboards import kb_start_entry, kb_faq_entry
from app.core.logging_core import get_logger
from app.identity.telegram_init_data import resolve_verified_profile_name
from app.services.referral_service import (
    ReferralOnboardingRejected,
    onboard_user_at_first_creation_in_transaction,
)
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
router = Router()

# Telegram sendPhoto uses the entry banner composed from the canonical logo.
_ENTRY_BANNER_PATH = Path(__file__).resolve().parent.parent / "assets" / "efhc_entry_banner.png"


def _extract_start_payload(message: Message) -> str | None:
    text = getattr(message, "text", None)
    if not isinstance(text, str):
        return None
    parts = text.strip().split(maxsplit=1)
    if len(parts) < 2:
        return None
    payload = parts[1].strip()
    return payload or None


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

    # Канон: реферальная принадлежность фиксируется только вместе с
    # первым созданием пользователя. Существующий пользователь, включая
    # 0 user, никогда не может быть привязан или перепривязан позднее.
    payload = _extract_start_payload(message)
    username = resolve_verified_profile_name({
        "username": sender.username,
        "first_name": getattr(sender, "first_name", None),
        "last_name": getattr(sender, "last_name", None),
    })
    if username is None:
        # Defer account creation to the authenticated WebApp manual-name flow.
        # Preserve the first-entry referral for the same registration transaction.
        await message.answer_photo(
            photo=FSInputFile(_ENTRY_BANNER_PATH),
            reply_markup=kb_start_entry(referral_start_param=payload),
        )
        return
    try:
        await onboard_user_at_first_creation_in_transaction(
            db,
            tg_id=tg_id,
            username=username,
            start_param=payload,
        )
    except ReferralOnboardingRejected as exc:
        logger.warning(
            "new user referral onboarding rejected: "
            "provider_subject=<redacted> reason=%s",
            exc.reason,
        )
        return
    except Exception:
        logger.exception("user onboarding failed")
        raise

    await message.answer_photo(
        photo=FSInputFile(_ENTRY_BANNER_PATH),
        reply_markup=kb_start_entry(),
    )


@router.message(Command("faq"))
async def cmd_faq(message: Message) -> None:
    """/faq — direct WebApp FAQ entry."""
    await message.answer(
        "FAQ",
        reply_markup=kb_faq_entry(),
    )

