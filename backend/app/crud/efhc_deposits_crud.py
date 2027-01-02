from __future__ import annotations

from typing import Any

from app.identity.auth_provider import AuthProvider
from app.identity.user_identities_storage_contract import (
    USER_IDENTITY_DEFAULT_TENANT,
)
from app.lib.time import utcnow
from app.models.admin_models import IdempotencyKey
from app.models.identity_models import UserIdentity
from app.models.ton_logs_models import TonInboxLog
from app.models.user_models import User
from app.models.wallets_models import WalletBinding
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession


async def read_deposit_idempotency(
    db: AsyncSession, *, key: str, scope: str
):
    return await db.execute(
        select(
            IdempotencyKey.used,
            IdempotencyKey.request_fingerprint,
            IdempotencyKey.response_code,
            IdempotencyKey.response_payload_json,
        )
        .where(IdempotencyKey.key == str(key))
        .where(IdempotencyKey.scope == scope)
        .limit(1)
    )


async def reserve_deposit_idempotency(
    db: AsyncSession,
    *,
    key: str,
    fingerprint: str,
    scope: str,
    expires_at: Any,
):
    return await db.execute(
        pg_insert(IdempotencyKey)
        .values(
            key=str(key),
            scope=scope,
            request_fingerprint=str(fingerprint),
            used=False,
            expires_at=expires_at,
        )
        .on_conflict_do_nothing(index_elements=[IdempotencyKey.key])
    )


async def store_deposit_response(
    db: AsyncSession,
    *,
    key: str,
    fingerprint: str,
    payload: dict[str, Any],
    response_code: int,
    scope: str,
    expires_at: Any,
):
    return await db.execute(
        update(IdempotencyKey)
        .where(IdempotencyKey.key == str(key))
        .values(
            scope=scope,
            request_fingerprint=str(fingerprint),
            used=True,
            response_code=int(response_code),
            response_payload_json=payload,
            expires_at=expires_at,
        )
    )


async def read_verified_telegram_subject(
    db: AsyncSession, global_id: int
):
    return await db.scalar(
        select(UserIdentity.provider_subject)
        .where(
            UserIdentity.global_id == int(global_id),
            UserIdentity.provider == AuthProvider.TELEGRAM.value,
            UserIdentity.provider_tenant
            == USER_IDENTITY_DEFAULT_TENANT,
            UserIdentity.status == "active",
            UserIdentity.is_verified.is_(True),
        )
        .limit(1)
    )


async def read_verified_telegram_global_id(
    db: AsyncSession, telegram_subject: int
):
    return await db.scalar(
        select(UserIdentity.global_id)
        .where(
            UserIdentity.provider == AuthProvider.TELEGRAM.value,
            UserIdentity.provider_tenant
            == USER_IDENTITY_DEFAULT_TENANT,
            UserIdentity.provider_subject == str(int(telegram_subject)),
            UserIdentity.status == "active",
            UserIdentity.is_verified.is_(True),
        )
        .limit(1)
    )


async def read_existing_global_id(db: AsyncSession, global_id: int):
    return await db.scalar(
        select(User.global_id)
        .where(User.global_id == int(global_id))
        .limit(1)
    )


async def read_verified_wallet_global_id(
    db: AsyncSession, addr_norm: str
):
    return await db.scalar(
        select(WalletBinding.global_id)
        .where(
            WalletBinding.wallet_address == addr_norm,
            WalletBinding.is_active.is_(True),
            WalletBinding.proof_verified.is_(True),
        )
        .order_by(WalletBinding.id.asc())
        .limit(1)
    )


async def read_materialized_deposit(db: AsyncSession, tx_hash: str):
    return await db.execute(
        select(TonInboxLog).where(TonInboxLog.tx_hash == tx_hash)
    )


async def lock_materialized_deposit(db: AsyncSession, tx_hash: str):
    return await db.execute(
        select(TonInboxLog)
        .where(TonInboxLog.tx_hash == tx_hash)
        .with_for_update()
    )


def mark_materialized_deposit_credited(
    inbox: TonInboxLog,
    *,
    global_id: int,
    credited_efhc: str,
    transport_meta: dict[str, Any],
) -> None:
    (
        'Project verified settlement to an already locked row, no '
        'financial write.'
    )
    if (
        inbox.resolved_global_id is not None
        and inbox.resolved_global_id != global_id
    ):
        raise RuntimeError("DEPOSIT_JOURNAL_OWNER_CONFLICT")
    now = utcnow()
    inbox.resolved_global_id = global_id
    inbox.meta = {
        **(inbox.meta or {}),
        **transport_meta,
        "credited_efhc": credited_efhc,
        "deposit_purpose": "direct_efhc_jetton_deposit",
    }
    inbox.status = "credited"
    inbox.processed_at = inbox.processed_at or now
    inbox.updated_at = now
    inbox.next_retry_at = None
    inbox.last_error = None
