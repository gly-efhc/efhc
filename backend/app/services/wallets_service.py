"""Wallet bindings service for TonConnect.

SSOT rules:
- Wallet ownership and read-side queries use canonical ``global_id``.
- Wallet proof/connect uses authenticated owner scope.
  Telegram subject is optional verified delivery metadata.
- wallet_connected := at least one active verified wallet binding.
- /wallets/connect requires Idempotency-Key and a verified
  TonConnect proof bound to owner/scope/domain/payload/address.

This module is infrastructure for wallet bindings only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from typing import cast

from app.core.config_core import get_settings
from app.core.logging_core import get_logger
from app.crud import vip_registry_crud as vip_history
from app.crud import wallets_crud as crud
from app.crud.transactions_crud import list_user_transfers_desc_cursor
from app.identity.types import (
    global_id_from_database,
    global_id_to_database,
    parse_global_id,
)
from app.lib.time import utcnow
from app.services import transactions_service as tx
from genesis_project_wallet import (
    PROJECT_WALLET_SOURCE,
    project_wallet_addresses,
)
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
settings = get_settings()
CORE_SCHEMA: str = getattr(settings, "DB_SCHEMA_CORE", "efhc_core")

WALLET_PROOF_REPLAY_TTL = timedelta(hours=24)
WALLET_CONNECT_IDEMPOTENCY_TTL = timedelta(days=7)


def _global_id_db(global_id: str) -> int:
    """Явная граница: внешний десятизначный global_id -> BIGINT БД."""
    return cast(int, global_id_to_database(parse_global_id(global_id)))


# ПОСТОЯННЫЙ ФАСАД СОВМЕСТИМОСТИ — НЕ ИСПОЛЬЗОВАТЬ В НОВОМ КОДЕ.
# Денежная логика остаётся в transactions_service; фасад сохранён,
# потому что
# удаление этого import seam уже вызывало регрессии. Business owner —
# только
# canonical десятизначный global_id.
async def credit_user_from_bank(
    db: AsyncSession,
    *,
    global_id: str,
    amount_efhc=None,
    amount=None,
    reason: str,
    idempotency_key: str,
    meta=None,
):
    return await tx.credit_user_from_bank(
        db,
        global_id=_global_id_db(global_id),
        amount_efhc=amount_efhc,
        amount=amount,
        reason=str(reason),
        idempotency_key=str(idempotency_key),
        meta=meta,
    )


# ПОСТОЯННЫЕ АЛИАСЫ СОВМЕСТИМОСТИ — НЕ ИСПОЛЬЗОВАТЬ В НОВОМ КОДЕ.
# Исторические импорты сохранены для совместимости; новые callers
# используют
# статусы canonical watcher/reconciliation service.
STATUS_CREDITED = "credited"
STATUS_ERROR_SYS = "error_retry"

# ---------------------------------------------------------------------
# ---------------------------------------------------------------------


class WalletConflict(Exception):
    pass


class InvalidWalletAddress(Exception):
    pass


class WalletProofRequired(Exception):
    pass


class WalletProofReplay(Exception):
    pass


def normalize_wallet_address(raw: str) -> str:
    """Return EFHC canonical TON address for wallet ownership."""
    from app.lib.ton_address import (
        TonAddressError,
        canonicalize_ton_address,
    )

    addr = str(raw or "").strip()
    if not addr:
        raise InvalidWalletAddress("INVALID_WALLET_ADDRESS")
    try:
        return cast(str, canonicalize_ton_address(addr))
    except TonAddressError as err:
        raise InvalidWalletAddress("INVALID_WALLET_ADDRESS") from err


@dataclass(slots=True)
class WalletBindingOut:
    id: int
    wallet_address: str
    wallet_app: str | None
    is_primary: bool
    is_active: bool
    proof_verified: bool
    created_at: str
    is_project_test: bool = False


async def list_wallets(
    db: AsyncSession,
    *,
    global_id: str,
    project_lease_hash: str | None = None,
) -> list[WalletBindingOut]:
    """Вернуть bindings по canonical ``global_id``."""
    rows = (
        (
            await crud.list_owner_wallets(
                db, {"global_id": _global_id_db(global_id)}
            )
        )
        .mappings()
        .all()
    )
    project_allowed = await _project_test_lease(
        db, global_id, project_lease_hash
    )
    return [
        WalletBindingOut(
            id=int(row["id"]),
            wallet_address=str(row["wallet_address"]),
            wallet_app=(
                str(row["wallet_app"]) if row["wallet_app"] else None
            ),
            is_primary=bool(row["is_primary"]),
            is_active=bool(row["is_active"]),
            proof_verified=bool(row["proof_verified"]),
            created_at=str(row["created_at"]),
            is_project_test=project_allowed
            and _is_project_test_row(row, _global_id_db(global_id)),
        )
        for row in rows
    ]


def _is_project_test_row(row, gid: int) -> bool:
    return (
        3001 <= gid <= 4000
        and row.get("proof_source") == PROJECT_WALLET_SOURCE
        and row.get("proof_verified") is False
        and row.get("proof_verified_at") is None
        and row.get("proof_payload_hash") is None
        and row.get("tg_id") is None
        and row.get("wallet_address") in project_wallet_addresses(gid)
    )


async def _project_test_lease(
    db: AsyncSession, global_id: str, lease_hash: str | None
) -> bool:
    if not lease_hash or not 3001 <= _global_id_db(global_id) <= 4000:
        return False
    target = (await crud.check_project_test_target(db)).scalar_one()
    if not target:
        return False
    return bool(
        (
            await crud.check_project_test_lease(
                db,
                {
                    "gid": _global_id_db(global_id),
                    "lease_hash": lease_hash,
                },
            )
        ).scalar_one()
    )


async def manage_project_test_wallet(
    db: AsyncSession,
    *,
    global_id: str,
    wallet_id: int,
    lease_hash: str | None,
    remove: bool,
) -> bool:
    if not lease_hash:
        return False
    await crud.lock_project_wallets(db)
    if not await _project_test_lease(db, global_id, lease_hash):
        raise WalletConflict("GENESIS_PROJECT_WALLET_LEASE_INVALID")
    gid = _global_id_db(global_id)
    rows = (
        (await crud.lock_owner_test_wallets(db, {"gid": gid}))
        .mappings()
        .all()
    )
    selected = next(
        (r for r in rows if r["id"] == int(wallet_id)), None
    )
    if selected is None:
        raise WalletConflict("WALLET_OWNER_MISMATCH")
    if not _is_project_test_row(selected, gid):
        return False
    if not selected["is_active"]:
        raise WalletConflict("GENESIS_PROJECT_WALLET_INACTIVE")
    active_verified = any(
        r["is_active"] and r["proof_verified"] for r in rows
    )
    if remove:
        await crud.delete_project_wallet(
            db, {"gid": gid, "wid": int(wallet_id)}
        )
        if selected["is_primary"]:
            remaining = [
                r
                for r in rows
                if r["id"] != int(wallet_id)
                and r["is_active"]
                and (
                    r["proof_verified"] or _is_project_test_row(r, gid)
                )
            ]
            next_primary = next(
                (r for r in remaining if r["proof_verified"]), None
            )
            if next_primary is None and not active_verified:
                next_primary = next(iter(remaining), None)
            if next_primary is not None:
                await crud.clear_project_primary(db, {"gid": gid})
                await crud.set_project_primary(
                    db, {"gid": gid, "wid": next_primary["id"]}
                )
    else:
        if active_verified:
            raise WalletConflict("VERIFIED_WALLET_PRIMARY_REQUIRED")
        await crud.select_project_primary(
            db, {"gid": gid, "wid": int(wallet_id)}
        )
    await db.commit()
    return True


async def get_verified_active_wallet(
    db: AsyncSession,
    *,
    global_id: str,
    wallet_id: int,
) -> WalletBindingOut | None:
    (
        'Разрешить выбранный wallet только внутри canonical owner '
        'boundary.'
    )
    row = (
        (
            await crud.read_verified_active_wallet(
                db,
                {
                    "wallet_id": int(wallet_id),
                    "global_id": _global_id_db(global_id),
                },
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return WalletBindingOut(
        id=int(row["id"]),
        wallet_address=str(row["wallet_address"]),
        wallet_app=(
            str(row["wallet_app"]) if row["wallet_app"] else None
        ),
        is_primary=bool(row["is_primary"]),
        is_active=bool(row["is_active"]),
        proof_verified=bool(row["proof_verified"]),
        created_at=str(row["created_at"]),
    )


async def has_active_wallet(
    db: AsyncSession,
    *,
    global_id: str,
) -> bool:
    """Проверить verified active binding canonical owner."""
    result = await crud.has_active_wallet(
        db, {"global_id": _global_id_db(global_id)}
    )
    return bool(result.first())


def _proof_token_hash(payload_token: str) -> str:
    token = str(payload_token or "").strip()
    if not token:
        raise WalletProofRequired("TONCONNECT_PROOF_REQUIRED")
    return sha256(token.encode("utf-8")).hexdigest()


async def _ensure_verified_proof_not_used(
    db: AsyncSession,
    *,
    proof_payload_hash: str,
) -> None:
    (
        'Запретить replay в 24h security window и освободить stale '
        'marker.'
    )

    cutoff = utcnow() - WALLET_PROOF_REPLAY_TTL
    await crud.purge_expired_proof_use(
        db, {"proof_hash": proof_payload_hash, "cutoff": cutoff}
    )
    row = (
        await crud.read_proof_use(
            db, {"proof_hash": proof_payload_hash, "cutoff": cutoff}
        )
    ).first()
    if row:
        raise WalletProofReplay("TONCONNECT_PROOF_REPLAY")


async def _mark_verified_proof_single_use(
    db: AsyncSession,
    *,
    global_id: str,
    provider_tg_id: int | None,
    wallet_address: str,
    proof_payload_hash: str,
    idempotency_key: str,
) -> None:
    res = await crud.insert_proof_use(
        db,
        {
            "global_id": _global_id_db(global_id),
            "tg_id": provider_tg_id,
            "addr": wallet_address,
            "proof_hash": proof_payload_hash,
            "ik": idempotency_key,
            "now": utcnow(),
        },
    )
    if res.first() is None:
        raise WalletProofReplay("TONCONNECT_PROOF_REPLAY")


async def connect_wallet(
    db: AsyncSession,
    *,
    global_id: str,
    provider_tg_id: int | None,
    address: str,
    wallet_app: str | None,
    idempotency_key: str,
    verified_proof_payload_token: str,
    verified_proof_source: str,
) -> dict:
    """Bind verified TON address to the canonical account owner."""
    logger.info(
        "wallet.connect attempt",
        extra={
            "audit__schema__version": "v1",
            "global_id": _global_id_db(global_id),
            "event": "wallet_connect",
            "result": "attempt",
        },
    )
    if not idempotency_key:
        raise ValueError("IDEMPOTENCY_REQUIRED")
    proof_hash = _proof_token_hash(verified_proof_payload_token)
    proof_source = str(verified_proof_source or "").strip()
    if not proof_source:
        raise WalletProofRequired("TONCONNECT_PROOF_REQUIRED")

    idk_cutoff = utcnow() - WALLET_CONNECT_IDEMPOTENCY_TTL
    await crud.purge_expired_connect_key(
        db,
        {
            "global_id": _global_id_db(global_id),
            "ik": idempotency_key,
            "cutoff": idk_cutoff,
        },
    )
    idk_row = (
        (
            await crud.read_connect_replay(
                db,
                {
                    "global_id": _global_id_db(global_id),
                    "ik": idempotency_key,
                    "cutoff": idk_cutoff,
                },
            )
        )
        .mappings()
        .first()
    )
    if idk_row:
        return {
            "wallet_id": int(idk_row["wallet_id"]),
            "wallet_address": str(idk_row["wallet_address"]),
            "is_connected": True,
        }

    addr = normalize_wallet_address(address)
    await _ensure_verified_proof_not_used(
        db, proof_payload_hash=proof_hash
    )
    owner = (await crud.read_address_owner(db, {"addr": addr})).first()
    if owner and str(global_id_from_database(owner[0])) != global_id:
        raise WalletConflict("WALLET_CONFLICT")

    row = (
        (
            await crud.read_owner_binding(
                db,
                {"addr": addr, "global_id": _global_id_db(global_id)},
            )
        )
        .mappings()
        .first()
    )
    now = utcnow()
    if row:
        wallet_id = int(row["id"])
        await crud.reactivate_verified_binding(
            db,
            {
                "id": wallet_id,
                "global_id": _global_id_db(global_id),
                "tg_id": provider_tg_id,
                "wallet_app": wallet_app,
                "proof_hash": proof_hash,
                "proof_source": proof_source,
                "now": now,
            },
        )
    else:
        wallet_id = int(
            (
                await crud.insert_verified_binding(
                    db,
                    {
                        "global_id": _global_id_db(global_id),
                        "tg_id": provider_tg_id,
                        "addr": addr,
                        "wallet_app": wallet_app,
                        "proof_hash": proof_hash,
                        "proof_source": proof_source,
                        "now": now,
                    },
                )
            ).scalar_one()
        )

    await _mark_verified_proof_single_use(
        db,
        global_id=global_id,
        provider_tg_id=provider_tg_id,
        wallet_address=addr,
        proof_payload_hash=proof_hash,
        idempotency_key=idempotency_key,
    )
    has_primary = (
        await crud.read_verified_primary(
            db, {"global_id": _global_id_db(global_id)}
        )
    ).first()
    if not has_primary:
        await _make_primary_tx(
            db, global_id=global_id, wallet_id=wallet_id
        )
    await _save_connect_idempotency(
        db,
        global_id=global_id,
        provider_tg_id=provider_tg_id,
        idempotency_key=idempotency_key,
        wallet_id=wallet_id,
        wallet_address=addr,
    )
    await vip_history.capture_verified_binding(
        db,
        global_id=_global_id_db(global_id),
        wallet_id=wallet_id,
    )
    await vip_history.reconcile_registry_vip_status(
        db, global_id=_global_id_db(global_id)
    )
    await db.commit()
    return {
        "wallet_id": wallet_id,
        "wallet_address": addr,
        "is_connected": True,
    }


async def _save_connect_idempotency(
    db: AsyncSession,
    *,
    global_id: str,
    provider_tg_id: int | None,
    idempotency_key: str,
    wallet_id: int,
    wallet_address: str,
) -> None:
    await crud.save_connect_key(
        db,
        {
            "global_id": _global_id_db(global_id),
            "tg_id": provider_tg_id,
            "ik": idempotency_key,
            "wallet_id": wallet_id,
            "addr": wallet_address,
            "now": utcnow(),
        },
    )


async def make_primary(
    db: AsyncSession,
    *,
    global_id: str,
    wallet_id: int,
) -> None:
    await _make_primary_tx(db, global_id=global_id, wallet_id=wallet_id)
    await db.commit()


async def _clear_vip_if_no_wallet_source(
    db: AsyncSession,
    *,
    global_id: str,
) -> bool:
    (
        'Reconcile all remaining verified wallets against the cached '
        'VIP list.'
    )
    return bool(
        await vip_history.reconcile_registry_vip_status(
            db,
            global_id=_global_id_db(global_id),
        )
    )


async def admin_reset_wallet_bindings(
    db: AsyncSession,
    *,
    global_id: str,
) -> int:
    gid = _global_id_db(global_id)
    result = await crud.reset_owner_bindings(
        db, {"global_id": gid, "now": utcnow()}
    )
    await vip_history.close_ineligible_bindings(db, global_id=gid)
    await _clear_vip_if_no_wallet_source(db, global_id=global_id)
    return int(getattr(result, "rowcount", 0) or 0)


async def deactivate_wallet(
    db: AsyncSession,
    *,
    global_id: str,
    wallet_id: int,
) -> None:
    (
        'Compatibility name: explicit detach физически освобождает '
        'binding.'
    )

    gid = _global_id_db(global_id)
    now = utcnow()
    deleted = (
        (
            await crud.delete_owner_binding(
                db, {"id": int(wallet_id), "global_id": gid}
            )
        )
        .mappings()
        .first()
    )
    if deleted is None:
        await db.commit()
        return

    wallet_address = str(deleted["wallet_address"])
    await vip_history.close_ineligible_bindings(
        db,
        global_id=gid,
        wallet_address=wallet_address,
    )
    await crud.delete_binding_connect_keys(
        db,
        {
            "global_id": gid,
            "wallet_id": int(wallet_id),
            "wallet_address": wallet_address,
        },
    )

    if bool(deleted["is_primary"]):
        await crud.promote_verified_primary(
            db, {"global_id": gid, "now": now}
        )

    await _clear_vip_if_no_wallet_source(db, global_id=global_id)
    await db.commit()


async def _make_primary_tx(
    db: AsyncSession,
    *,
    global_id: str,
    wallet_id: int,
) -> None:
    now = utcnow()
    await crud.clear_owner_primary(
        db, {"global_id": _global_id_db(global_id), "now": now}
    )
    result = await crud.set_verified_primary(
        db,
        {
            "id": wallet_id,
            "global_id": _global_id_db(global_id),
            "now": now,
        },
    )
    if int(getattr(result, "rowcount", 0) or 0) != 1:
        raise ValueError(
            "Подтверждённый wallet binding владельца не найден"
        )
    await vip_history.capture_verified_binding(
        db,
        global_id=_global_id_db(global_id),
        wallet_id=wallet_id,
    )


# -------------------------------------------------------------------
# ПОСТОЯННЫЙ ФАСАД СОВМЕСТИМОСТИ — НЕ ИСПОЛЬЗОВАТЬ В НОВОМ КОДЕ.
# Истина подтверждения —
# payment_reconciliation_service.confirm_payment_intent;
# этот вход сохранён как совместимый seam после cleanup-регрессий.
# -------------------------------------------------------------------


async def _confirm_payment_intent(
    db: AsyncSession,
    *,
    intent_id: int,
    global_id: str,
    provider_tg_id: int | None,
    purpose: str,
    payload: str,
    tx_hash: str,
    amount_asset,
    asset: str,
    external_amount_atomic: int | str | None = None,
    external_decimals: int | None = None,
    to_address: str,
    trusted_operation_at: datetime | None = None,
    server_first_seen_at: datetime | None = None,
) -> str:
    from .watcher_service import _confirm_payment_intent as _confirm

    result = await _confirm(
        db,
        intent_id=int(intent_id),
        global_id=global_id,
        provider_tg_id=(
            int(provider_tg_id) if provider_tg_id is not None else None
        ),
        purpose=str(purpose),
        payload=str(payload),
        tx_hash=str(tx_hash),
        amount_asset=amount_asset,
        asset=str(asset),
        external_amount_atomic=external_amount_atomic,
        external_decimals=external_decimals,
        to_address=str(to_address),
        trusted_operation_at=trusted_operation_at,
        server_first_seen_at=server_first_seen_at,
        credit_user_from_bank_fn=credit_user_from_bank,
    )
    return str(result)


async def list_balance_history(
    db: AsyncSession,
    *,
    global_id: str,
    limit: int,
    next_cursor: str | None,
):
    (
        'Read the canonical transfer ledger without changing its '
        'cursor contract.'
    )
    return await list_user_transfers_desc_cursor(
        db,
        global_id=_global_id_db(global_id),
        limit=limit,
        next_cursor=next_cursor,
    )
