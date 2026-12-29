"""Owner-bound Telegram referral cards, independent of the Mini App."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urljoin

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultMpeg4Gif,
    SwitchInlineQueryChosenChat,
)
from app.core.database_core import get_session_factory
from app.identity.telegram_referral_invite import _web_root
from app.services.bot_account_service import (
    get_user_by_telegram_subject,
)
from app.services.notification_preferences_service import (
    read_synced_notification_language,
)
from app.services.referral_service import (
    build_referral_link,
    get_or_create_referral_code,
)

INVITE_CALLBACK = "efhc:referral_invite"
INVITE_QUERY = "efhc_invite"
INVITE_IMAGE = (
    Path(__file__).resolve().parent / "assets" / "efhc-city-lights.jpg"
)
_COPY = json.loads(
    (
        Path(__file__).resolve().parent.parent
        / "identity"
        / "referral_invitation_copy.json"
    ).read_text(encoding="utf-8")
)
_LABELS = json.loads(
    Path(__file__)
    .with_name("referral_invite_labels.json")
    .read_text(encoding="utf-8")
)
_TITLE = "⚡ EFHC — Energy for Humanity Coin"


def invite_locale(language_code: str | None) -> str:
    raw = (language_code or "").strip().lower().replace("_", "-")
    if raw == "pt-br":
        return "pt-BR"
    base = raw.split("-", 1)[0]
    if base == "pt":
        return "pt-PT"
    return base if base in _COPY else "en"


def referral_entry_button(locale: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=_LABELS[locale][0], callback_data=INVITE_CALLBACK
    )


def account_required_text(locale: str) -> str:
    return str(_LABELS[locale][2])


async def owner_invite_details(
    telegram_id: int,
    telegram_language: str | None,
) -> tuple[str | None, str]:
    # Verified Telegram owner only. The app's synchronized choice is
    # authoritative; Telegram is a fallback only before language
    # selection.
    # The existing referral code transaction remains independently
    # owned.
    fallback = invite_locale(telegram_language)
    async with get_session_factory().begin() as db:
        owner = await get_user_by_telegram_subject(
            db, tg_id=telegram_id
        )
        if owner is None or not owner.is_active:
            return None, fallback
        global_id = int(owner.global_id)
        language = await read_synced_notification_language(
            db, global_id=global_id
        )
        code = await get_or_create_referral_code(
            db, inviter_global_id=global_id
        )
    return build_referral_link(code), invite_locale(
        language
    ) if language is not None else fallback


def invite_caption(locale: str, link: str) -> str:
    item = _COPY[locale]
    return "\n\n".join((_TITLE, item["body"], item["invite"], link))


def invite_keyboard(
    locale: str, link: str, *, allow_share: bool
) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=_COPY[locale]["action"], url=link)]
    ]
    if allow_share:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_LABELS[locale][1],
                    switch_inline_query_chosen_chat=SwitchInlineQueryChosenChat(
                        query=INVITE_QUERY,
                        allow_user_chats=True,
                        allow_group_chats=True,
                        allow_channel_chats=True,
                        allow_bot_chats=False,
                    ),
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def inline_invitation(
    locale: str, link: str
) -> InlineQueryResultMpeg4Gif:
    root = _web_root()
    return InlineQueryResultMpeg4Gif(
        id="efhc_invitation",
        mpeg4_url=urljoin(
            root, "assets/referral-invite/efhc-daily-earth.mp4"
        ),
        thumbnail_url=urljoin(
            root, "assets/referral-invite/efhc-city-lights-thumb.jpg"
        ),
        mpeg4_width=1200,
        mpeg4_height=628,
        mpeg4_duration=6,
        thumbnail_mime_type="image/jpeg",
        title=_TITLE,
        caption=invite_caption(locale, link),
        parse_mode=None,
        reply_markup=invite_keyboard(locale, link, allow_share=False),
    )
