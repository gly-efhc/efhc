"""One bounded, read-only Telegram fetch per uncollected verified TEST identity.

No messages, no new identity, no production entry point, no financial fields.
Network request precedes the transaction; a fresh verified entry wins any race.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from app.bot.bot import get_bot
from app.core.database_core import db_session
from app.crud import provider_identity_crud as persistence
from app.crud.identity_registration_crud import lock_identity_key
from app.identity.auth_provider import AuthProvider
from app.identity.identity_resolver import _identity_advisory_lock_key
from app.identity.telegram_profile import fetch_verified_telegram_profile, apply_telegram_display
from app.identity.user_identities_storage_contract import USER_IDENTITY_DEFAULT_TENANT, UserIdentityStatus
from app.models.identity_models import UserIdentity

log = logging.getLogger("efhc.demo_backend.telegram_profile_refresh")
MAX_INITIAL_ACCOUNTS = 64


async def refresh_missing_telegram_profiles() -> dict[str, int]:
    result = {"eligible": 0, "updated": 0, "unavailable": 0, "already_fresh": 0}
    try:
        async with db_session() as db:
            identities = list((await db.execute(
                select(UserIdentity.global_id, UserIdentity.provider_subject)
                .where(
                    UserIdentity.provider == AuthProvider.TELEGRAM.value,
                    UserIdentity.provider_tenant == USER_IDENTITY_DEFAULT_TENANT,
                    UserIdentity.status == UserIdentityStatus.ACTIVE.value,
                    UserIdentity.is_verified.is_(True),
                    UserIdentity.verified_at.is_not(None),
                    ~UserIdentity.provider_metadata.has_key("telegram_profile_observed_at"),  # noqa: W601
                )
                .order_by(UserIdentity.id).limit(MAX_INITIAL_ACCOUNTS)
            )).all())
        result["eligible"] = len(identities)
        bot = get_bot() if identities else None
        for global_id, subject in identities:
            try:
                fields = await fetch_verified_telegram_profile(bot, subject) if bot is not None else None
                if fields is None:
                    result["unavailable"] += 1
                    continue
                observed_at = datetime.now(UTC)
                async with db_session() as db:
                    async with db.begin():
                        await lock_identity_key(db, lock_key=_identity_advisory_lock_key(
                            provider=AuthProvider.TELEGRAM, provider_tenant=USER_IDENTITY_DEFAULT_TENANT,
                            provider_subject=subject,
                        ))
                        user = await persistence.lock_account_user(db, global_id=int(global_id))
                        identity = await persistence.lock_provider_identity(
                            db, provider=AuthProvider.TELEGRAM.value,
                            tenant=USER_IDENTITY_DEFAULT_TENANT, provider_subject=subject,
                        )
                        if (user is None or identity is None or identity.global_id != global_id
                                or identity.status != UserIdentityStatus.ACTIVE.value
                                or not identity.is_verified or identity.verified_at is None):
                            result["unavailable"] += 1
                            continue
                        if (identity.provider_metadata or {}).get("telegram_profile_observed_at"):
                            result["already_fresh"] += 1
                            continue
                        identity.provider_metadata = fields.metadata(identity.provider_metadata, observed_at)
                        apply_telegram_display(user, fields)
                    result["updated"] += 1
            except Exception:
                # Never log the chat, identifier, Telegram payload or request URL.
                result["unavailable"] += 1
    except Exception:
        log.warning("TEST Telegram profile collection unavailable")
    log.info("TEST_TELEGRAM_PROFILE_REFRESH eligible=%d updated=%d unavailable=%d already_fresh=%d",
             result["eligible"], result["updated"], result["unavailable"], result["already_fresh"])
    return result
