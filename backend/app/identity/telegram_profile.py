(
    'Verified Telegram profile fields; the EFHC editable name is a '
    'separate projection.'
)

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.models.user_models import User


def _clean(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    clean = value.strip()
    return (
        clean
        if clean and len(clean) <= 64 and "\x00" not in clean
        else None
    )


@dataclass(frozen=True, slots=True, repr=False)
class TelegramProfileFields:
    first_name: str | None
    last_name: str | None
    username: str | None

    @classmethod
    def from_verified(
        cls, source: Mapping[str, object]
    ) -> TelegramProfileFields:
        return cls(
            _clean(source.get("first_name")),
            _clean(source.get("last_name")),
            _clean(source.get("username")),
        )

    @property
    def display_name(self) -> str | None:
        if not self.first_name:
            return None
        return " ".join(
            part for part in (self.first_name, self.last_name) if part
        )[:64].rstrip()

    def metadata(
        self, existing: object, observed_at: datetime
    ) -> dict[str, object]:
        meta = dict(existing) if isinstance(existing, dict) else {}
        meta.update(
            {
                "first_name": self.first_name,
                "last_name": self.last_name,
                "username": self.username,
                "telegram_profile_observed_at": observed_at.isoformat(),
            }
        )
        return meta


def split_display_name(value: str | None) -> tuple[str, str]:
    first, _, last = (value or "").strip().partition(" ")
    return first, last.strip()


def apply_telegram_display(
    user: User, profile: TelegramProfileFields, *, fresh: bool = False
) -> None:
    (
        'Caller locks owner. Only the exact approved presentation keys '
        'can change.'
    )
    meta = dict(user.meta or {})
    source = meta.get("profile_name_source")
    if source in {"manual", "legacy", "test_fixture"}:
        return
    display = profile.display_name
    if not display:
        return
    current = (user.username or "").strip()
    login = profile.username
    same_login = bool(
        login
        and current.removeprefix("@").casefold() == login.casefold()
    )
    if fresh or source == "telegram" or not current or same_login:
        first, last = profile.first_name or "", profile.last_name or ""
        user.username = display
        meta.update(
            profile_first_name=first,
            profile_last_name=last,
            profile_name_source="telegram",
        )
    else:
        # Old EFHC name has no provenance flag. OWNER preserves every
        # nonmatching name, without assuming that it was set
        # automatically.
        first, last = split_display_name(current)
        meta.update(
            profile_first_name=first,
            profile_last_name=last,
            profile_name_source="legacy",
        )
    if user.meta != meta:
        user.meta = meta


async def fetch_verified_telegram_profile(
    bot: Any, subject: str
) -> TelegramProfileFields | None:
    (
        'Fetch the three current profile fields through the already '
        'authorized bot.'
    )
    try:
        tg_id = int(subject)
    except (TypeError, ValueError):
        return None
    if tg_id <= 0 or str(tg_id) != subject:
        return None
    chat = await asyncio.wait_for(bot.get_chat(tg_id), timeout=10)
    if chat.id != tg_id or chat.type != "private":
        return None
    fields = TelegramProfileFields.from_verified(
        {
            "first_name": chat.first_name,
            "last_name": chat.last_name,
            "username": chat.username,
        }
    )
    return fields if fields.display_name else None
