"""Telegram inline keyboards for EFHC Bot (aiogram v3).

Buttons are navigation-only:
- open WebApp URLs
- only the existing root and FAQ entry routes.
"""

from __future__ import annotations

from urllib.parse import urlencode

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)
from app.core.config_core import get_settings

settings = get_settings()


def _webapp_url(path: str = "") -> str:
    """Build absolute WebApp URL for a path.

    Returns empty string if WEBAPP_URL is not configured.
    """
    base = (getattr(settings, "WEBAPP_URL", None) or "").rstrip("/")
    if not base:
        # Without WEBAPP_URL no external navigation button is generated.
        return ""
    if not path:
        return base
    if not path.startswith("/"):
        path = "/" + path
    return base + path


def kb_start_entry(
    *, referral_start_param: str | None = None
) -> InlineKeyboardMarkup:
    """The entry window exposes only Start Generation and FAQ, in that order."""
    root_url = _webapp_url("/")
    if root_url and referral_start_param:
        root_url += ("&" if "?" in root_url else "?") + urlencode(
            {"referral_start_param": referral_start_param}
        )
    faq_url = _webapp_url("/faq")
    rows = []
    if root_url and faq_url:
        rows = [
            [
                InlineKeyboardButton(
                    text="Start Generation", web_app=WebAppInfo(url=root_url)
                )
            ],
            [
                InlineKeyboardButton(
                    text="FAQ", web_app=WebAppInfo(url=faq_url)
                )
            ],
        ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_faq_entry() -> InlineKeyboardMarkup:
    """Retain only the existing FAQ route."""
    url = _webapp_url("/faq")
    rows = (
        [
            [
                InlineKeyboardButton(
                    text="FAQ", web_app=WebAppInfo(url=url)
                )
            ]
        ]
        if url
        else []
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)
