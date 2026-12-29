(
    'Auth-bound, on-demand Telegram prepared referral invitation.\n\n'
    'No message is sent by this adapter. The user chooses the '
    'destination in the\nMini App share dialog. Never accept a client '
    'user id, URL or caption.\n'
)

from __future__ import annotations

import asyncio
import json
import secrets
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

from app.core.config_core import get_settings
from app.crud.referrals_crud import read_referral_code
from app.identity.auth_context import AuthContext
from app.identity.auth_provider import AuthProvider
from app.services.referral_service import build_referral_link
from sqlalchemy.ext.asyncio import AsyncSession

_INVITE_COPY = json.loads(
    (
        Path(__file__).with_name("referral_invitation_copy.json")
    ).read_text(encoding="utf-8")
)
INVITATION_LOCALES = frozenset(_INVITE_COPY)
_TITLE = "⚡ EFHC — Energy for Humanity Coin"


class ReferralInviteUnavailable(RuntimeError):
    """Conservative fallback to the existing direct invitation link."""


def _web_root() -> str:
    settings = get_settings()
    raw = str(
        settings.WEBAPP_URL
        or settings.FRONTEND_URL
        or settings.APP_URL
        or ""
    ).strip()
    try:
        parsed = urlsplit(raw)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            raise ValueError("invalid web root")
        return urlunsplit(
            (
                "https",
                parsed.netloc,
                parsed.path.rstrip("/") + "/",
                "",
                "",
            )
        )
    except (ValueError, TypeError):
        raise ReferralInviteUnavailable(
            "invitation media unavailable"
        ) from None


def _authenticated_telegram_subject(context: AuthContext) -> int:
    if context.provider is not AuthProvider.TELEGRAM:
        raise ReferralInviteUnavailable(
            "Telegram authentication required"
        )
    subject = context.provider_subject
    if (
        not subject.isascii()
        or not subject.isdecimal()
        or len(subject) > 16
    ):
        raise ReferralInviteUnavailable(
            "Telegram authentication required"
        )
    number = int(subject)
    if not 0 < number < (1 << 52):
        raise ReferralInviteUnavailable(
            "Telegram authentication required"
        )
    return number


async def prepare_telegram_referral_invite(
    db: AsyncSession,
    *,
    context: AuthContext,
    locale: str,
) -> tuple[str, int]:
    subject = _authenticated_telegram_subject(context)
    if locale not in INVITATION_LOCALES:
        raise ReferralInviteUnavailable("unsupported invitation locale")
    settings = get_settings()
    if not settings.BOT_TOKEN or not settings.BOT_USERNAME:
        raise ReferralInviteUnavailable("invitation unavailable")
    web_root = _web_root()
    # The normal referral page owns issuing/persisting a code.
    # Invitation
    # preparation only reads that already-issued code and never writes
    # DB state.
    code = await read_referral_code(db, int(context.global_id))
    if not code:
        raise ReferralInviteUnavailable("invitation unavailable")
    url = build_referral_link(code)
    item = _INVITE_COPY[locale]
    try:
        from aiogram import Bot
        from aiogram.types import (
            InlineKeyboardButton,
            InlineKeyboardMarkup,
            InlineQueryResultMpeg4Gif,
        )

        bot = Bot(str(settings.BOT_TOKEN))
        try:
            prepared = await asyncio.wait_for(
                bot.save_prepared_inline_message(
                    user_id=subject,
                    result=InlineQueryResultMpeg4Gif(
                        id=secrets.token_hex(12),
                        mpeg4_url=urljoin(
                            web_root,
                            "assets/referral-invite/efhc-daily-earth.mp4",
                        ),
                        thumbnail_url=urljoin(
                            web_root,
                            "assets/referral-invite/efhc-city-lights-thumb.jpg",
                        ),
                        mpeg4_width=1200,
                        mpeg4_height=628,
                        mpeg4_duration=6,
                        thumbnail_mime_type="image/jpeg",
                        caption="\n\n".join(
                            (_TITLE, item["body"], item["invite"])
                        ),
                        reply_markup=InlineKeyboardMarkup(
                            inline_keyboard=[
                                [
                                    InlineKeyboardButton(
                                        text=item["action"], url=url
                                    )
                                ]
                            ]
                        ),
                    ),
                    allow_user_chats=True,
                    allow_group_chats=True,
                    allow_channel_chats=True,
                    allow_bot_chats=False,
                ),
                timeout=12,
            )
            expiry = prepared.expiration_date
            if isinstance(expiry, datetime):
                epoch = int(expiry.timestamp())
            elif isinstance(expiry, int) and not isinstance(
                expiry, bool
            ):
                epoch = expiry
            else:
                raise ReferralInviteUnavailable(
                    "invitation expiry unavailable"
                )
            return str(prepared.id), epoch
        finally:
            await bot.session.close()
    except Exception:
        # Telegram error payloads may carry account/transport data. Do
        # not
        # expose them to the client or convert failure into unsolicited
        # sends.
        raise ReferralInviteUnavailable(
            "invitation unavailable"
        ) from None
