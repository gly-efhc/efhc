# backend/app/services/admin/admin_withdrawals_service.py
# ======================================================================
# EFHC Bot — Сервис выдачи EFHC и NFT (выводы, бонусы)
# ----------------------------------------------------------------------
# Назначение модуля:
# • Управление заявками на вывод EFHC пользователями.
# • Legacy-контур бонусных выплат EFHC (bonus_awards) guarded/no-op.
#
# Жёсткие каноны:
# 1) НЕТ внутренних переводов между пользователями (P2P).
# Любое движение EFHC:
# Банк ↔ Пользователь
# и только через банковский сервис (transactions_service).
# 2) Все бонусные начисления идут только в бонусный баланс пользователя
# (bonus_balance / bonus ветка банка).
# 3) Все операции (выводы, бонусы) ИДЕМПОТЕНТНЫ:
# - обязательный idempotency_key (админ/система передаёт его явно),
# - повторные вызовы с тем же ключом не создают дублей.
# 4) Для бонусов есть возможность фильтрации по VIP-статусу
# пользователя (is_vip) для приоритизации обработки.
# 5) Изменение статусов в таблицах:
# • withdrawal_requests: PENDING → PAID/REJECTED/CANCELED
# • bonus_awards:       LEGACY_BONUS_AWARDS_NO_ACTIVE_TABLE.
#
# Где храним данные:
# • efhc_core.withdraw_requests — заявки на вывод EFHC.
# • efhc_admin.bonus_awards — legacy/dead-code таблица, неактивна.
#
# ВНИМАНИЕ:
# • Финансовые изменения балансов всегда делегируются в
# app.services.transactions_service
# и нигде в этом модуле балансы пользователей напрямую не обновляются.
# ======================================================================

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal
from time import monotonic
from typing import Any, Literal

from app.contracts.ton_watcher_contract import TonAPIEvent
from app.core.config_core import get_settings
from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.core.sql_aliases_core import canon_schema
from app.core.utils_core import (
    format_decimal_str,
)
from app.crud import scheduler_maintenance_crud as progress_crud
from app.crud.admin import admin_withdrawals_crud as crud
from app.domain.finance.efhc_amounts import (
    EFHC_DECIMALS as EFHC_DECIMALS,
)
from app.domain.ton_provider_schedule import (
    Provider,
    ProviderPassBudget,
)
from app.identity.api_contract import ApiExternalGlobalId
from app.integrations.ton_sdk_incoming import lookup_exact_sdk_incoming
from app.integrations.ton_sdk_payout_receipt import (
    PayoutReadBudget,
    discover_reserved_payout_receiver,
    external_message_commitment,
    observe_legacy_payout_receiver,
    resolve_external_payout_receiver,
)
from app.lib.ton_tx_hash import tx_hash_identity
from app.schemas.id_schemas import ApiLifetimeId
from app.services.common_errors import EfhcConflictError
from app.services.outcome_service import (
    build_withdraw_outcome_bundle,
    save_withdraw_outcome_event,
    send_withdraw_outcome_telegram_notification,
)
from app.services.transactions_service import (
    credit_user_bonus_from_bank,
    credit_user_from_bank_nocommit,
    debit_user_to_bank_nocommit,
)
from app.services.wallets_service import (
    InvalidWalletAddress,
    normalize_wallet_address,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession

from .admin_logging import AdminLogger
from .admin_notifications import AdminNotifier
from .admin_rbac import RBAC, AdminRole, AdminUser
from .admincommoncrud import AdminCommonCrud

logger = get_logger(__name__)
S = get_settings()

SCHEMA_ADMIN: str = canon_schema(
    getattr(S, "DB_SCHEMA_ADMIN", "efhc_admin") or "efhc_admin",
)
SCHEMA_CORE: str = canon_schema(
    getattr(S, "DB_SCHEMA_CORE", "efhc_core") or "efhc_core",
)


async def _deliver_withdraw_notifications_after_commit(
    db: AsyncSession,
    *,
    bundle: Any,
    notification_id: int,
    event: str,
    message: str,
) -> None:
    """Доставить сетевые withdrawal-уведомления только после commit."""
    try:
        delivered = await send_withdraw_outcome_telegram_notification(
            db,
            bundle=bundle,
        )
        await db.commit()
        bundle.metadata["telegram_delivery"] = (
            "not_applicable"
            if bundle.tg_id is None or bundle.outcome_kind != "success"
            else "sent"
            if delivered
            else "failed"
        )
    except Exception as exc:
        await db.rollback()
        bundle.metadata["telegram_delivery"] = "unknown"
        logger.warning(
            "post-commit withdrawal outcome delivery failed: %s",
            exc,
        )
    try:
        await AdminNotifier.send_telegram_after_commit(
            notification_id=int(notification_id),
            event=event,
            message=message,
        )
    except Exception as exc:
        logger.warning(
            "post-commit Admin withdrawal notification failed: %s",
            exc,
        )


def _normalize_withdraw_tx_hash(value: str | None) -> str:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("WITHDRAWAL_TX_HASH_REQUIRED")
    if not (16 <= len(raw) <= 128):
        raise ValueError("WITHDRAWAL_TX_HASH_INVALID")
    if any(ch.isspace() or ord(ch) < 33 or ord(ch) > 126 for ch in raw):
        raise ValueError("WITHDRAWAL_TX_HASH_INVALID")
    return raw


def _withdraw_event_matches_amount(
    event: TonAPIEvent, amount_efhc: Decimal
) -> bool:
    expected_atomic = d8(amount_efhc) * (Decimal(10) ** EFHC_DECIMALS)
    return event.amount_asset == expected_atomic


async def _verify_withdrawal_tx_onchain(
    *,
    tx_hash: str,
    recipient_address: str,
    amount_efhc: Decimal,
    expected_sender: str | None = None,
    budget: ProviderPassBudget | None = None,
    provider_only: Provider | None = None,
) -> TonAPIEvent:
    (
        'Verify one EFHC Jetton payout against recipient-side TON '
        'history.\n\n    This is deliberately fail-closed: absence, '
        'wrong asset/master or wrong\n    amount never upgrades a '
        'withdrawal to PAID.\n    '
    )
    tx = _normalize_withdraw_tx_hash(tx_hash)
    recipient = str(recipient_address or "").strip()
    if not recipient:
        raise EfhcConflictError("WITHDRAWAL_RECIPIENT_ADDRESS_REQUIRED")

    if provider_only is not None:
        event = await lookup_exact_sdk_incoming(
            recipient, tx, efhc_only=True, budget=budget,
            provider_only=provider_only,
        )
    else:
        event = (
            await lookup_exact_sdk_incoming(
                recipient, tx, efhc_only=True, budget=budget
            )
            if budget is not None
            else await lookup_exact_sdk_incoming(
                recipient, tx, efhc_only=True
            )
        )
    if event is None:
        raise EfhcConflictError("WITHDRAWAL_TX_NOT_CONFIRMED_ONCHAIN")
    if not _withdraw_event_matches_amount(event, amount_efhc):
        raise EfhcConflictError("WITHDRAWAL_TX_ONCHAIN_MISMATCH")
    if expected_sender is not None:
        try:
            actual_sender = normalize_wallet_address(
                str(event.from_address)
            )
        except InvalidWalletAddress as exc:
            raise EfhcConflictError(
                "WITHDRAWAL_TX_ONCHAIN_MISMATCH"
            ) from exc
        if actual_sender != normalize_wallet_address(expected_sender):
            raise EfhcConflictError("WITHDRAWAL_TX_ONCHAIN_MISMATCH")
    return event


async def _claim_withdrawal_tx_hash(
    db: AsyncSession,
    *,
    withdrawal_id: int,
    tx_hash: str,
) -> None:
    (
        'Serialize tx-hash ownership and reject reuse by another '
        'withdrawal.'
    )
    canonical_hash, aliases, _ = tx_hash_identity(tx_hash)
    await crud.lock_payout_hash(db, {"tx_hash": canonical_hash})
    other = (
        await crud.read_conflicting_payout(
            db,
            {
                "aliases": aliases,
                "wid": int(withdrawal_id),
            },
        )
    ).scalar_one_or_none()
    if other is not None:
        raise EfhcConflictError("WITHDRAWAL_TX_HASH_ALREADY_USED")


_Q = Decimal(1).scaleb(-EFHC_DECIMALS)

LEGACY_BONUS_AWARDS_NO_ACTIVE_TABLE = (
    "LEGACY_BONUS_AWARDS_NO_ACTIVE_TABLE"
)


def d8(x: Any) -> Decimal:
    """Округление вниз до EFHC_DECIMALS знаков (канон для EFHC)."""
    return Decimal(str(x)).quantize(_Q, rounding=ROUND_DOWN)


async def _legacy_bonus_awards_table_exists(db: AsyncSession) -> bool:
    """Return True only if the deprecated bonus_awards table exists.

    DB drift closure canon: bonus_awards is not an active table.
    Historical references require this explicit legacy guard.
    """
    r: Result = await crud.probe_legacy_bonus_table(
        db, {"schema": SCHEMA_ADMIN}
    )
    return r.fetchone() is not None


async def _ensure_legacy_bonus_awards_table(db: AsyncSession) -> None:
    """Fail closed when legacy bonus_awards table is not present."""
    if await _legacy_bonus_awards_table_exists(db):
        return
    raise ValueError(
        LEGACY_BONUS_AWARDS_NO_ACTIVE_TABLE
        + ": bonus_awards is documented legacy/dead code"
    )


# ======================================================================
# Общие DTO и перечисления
# ======================================================================

_WithdrawSt = Literal[
    "PENDING",
    "PAID",
    "REJECTED",
    "CANCELED",
]


class WithdrawalStatus(str):
    """Статусы заявок на вывод EFHC."""

    PENDING = "PENDING"  # создана, ждёт обработки
    PAID = "PAID"  # успешно выплачена
    REJECTED = "REJECTED"  # отклонена админом
    CANCELED = "CANCELED"  # отменена


class BonusAwardStatus(str):
    """Статусы бонусных выплат EFHC (bonus_awards)."""

    PENDING = "PENDING"
    PAID = "PAID"
    REJECTED = "REJECTED"
    ERROR = "ERROR"


class WithdrawalFilters(BaseModel):
    """Фильтры заявок по canonical account owner."""

    global_id: ApiExternalGlobalId | None = None
    request_id: ApiLifetimeId | None = None
    status: _WithdrawSt | None = None
    vip_only: bool = False
    limit: int = Field(100, ge=1, le=500)
    offset: int = Field(0, ge=0)
    sort_desc: bool = True


class BonusAwardFilters(BaseModel):
    """Фильтры исторических бонусов по resolved global_id."""

    global_id: ApiExternalGlobalId | None = None
    status: _WithdrawSt | None = None
    source: str | None = None
    vip_only: bool = False
    limit: int = Field(100, ge=1, le=500)
    offset: int = Field(0, ge=0)
    sort_desc: bool = True


class WithdrawalRecord(BaseModel):
    """Строка списка заявок по canonical owner."""

    id: ApiLifetimeId
    global_id: ApiExternalGlobalId
    amount_efhc: str
    status: str
    external_address: str | None
    tx_hash: str | None
    created_at: str
    processed_at: str | None
    error_message: str | None
    is_vip: bool
    payout_pending_confirmation: bool = False
    payout_asset: str = "EFHC"
    tonconnect_transport_kind: str | None = "jetton_transfer"
    jetton_master_address: str | None = None
    jetton_decimals: int | None = None
    fee_message_ton_amount: str | None = None


class BonusAwardRecord(BaseModel):
    """Историческая bonus_awards строка с resolved owner."""

    id: int
    global_id: ApiExternalGlobalId
    amount_efhc: str
    status: str
    source: str
    created_at: str
    processed_at: str | None
    meta_json: str | None
    is_vip: bool


class WithdrawalPayoutReserveRequest(BaseModel):
    """Pre-execution reservation request for an Admin wallet payout.

    Sender is the temporary wallet execution address for this payout.
    Admin authority is authenticated RBAC; the actual sender is proved
    by the exact final on-chain receipt, never by a profile binding.
    """

    sender_wallet_address: str | None = Field(
        default=None, max_length=255
    )
    wallet_provider: str | None = Field(default=None, max_length=64)


class WithdrawalApproveRequest(BaseModel):
    """
    Запрос на подтверждение/выплату заявки на вывод.

    tx_hash                — внешний tx, можно указать позже.
    payout_ref             — proof/ref строки wallet-send события.
    wallet_send_confirmed  — был ли подтверждён факт нажатия Send.
    wallet_provider        — Tonkeeper / MyTonWallet / другой runtime.
    sender_wallet_address  — адрес кошелька оператора.
    idempotency_key        — ключ идемпотентности дебета.
    """

    tx_hash: str | None = None
    external_message_boc: str | None = Field(
        default=None, max_length=10924
    )
    payout_ref: str | None = Field(default=None, max_length=255)
    wallet_send_confirmed: bool = False
    wallet_provider: str | None = Field(default=None, max_length=64)
    sender_wallet_address: str | None = Field(
        default=None,
        max_length=255,
    )
    confirmation_mode: Literal["wallet_send", "manual"] | None = None
    reason: str | None = Field(default=None, max_length=500)
    comment_override: str | None = Field(default=None, max_length=1500)
    comment_auto_translated: bool = False
    idempotency_key: str = Field(..., min_length=1, max_length=128)

    @field_validator("idempotency_key")
    def _v_idem(cls, v: str) -> str:
        """Валидация idempotency_key."""
        v = (v or "").strip()
        if not v:
            raise ValueError("idempotency_key обязателен")
        return v


class WithdrawalPayoutRejectionRequest(BaseModel):
    (
        'Authenticated terminal pre-send outcome for one exact '
        'reservation.\n\n    A wallet refusal requires RPC code 300. A '
        'proven local non-dispatch\n    event is distinct; unknown '
        'outcomes after wallet invocation cannot use it.\n    '
    )

    model_config = ConfigDict(extra="forbid", strict=True)
    wallet_outcome: Literal["user_rejected", "client_not_dispatched"]
    wallet_rejection_code: Literal[300] | None = None
    query_id: str = Field(pattern=r"^[1-9][0-9]{0,19}$")
    payout_ref: str = Field(min_length=1, max_length=128)
    sender_wallet_address: str = Field(min_length=1, max_length=255)
    idempotency_key: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def _validate_wallet_outcome(
        self,
    ) -> WithdrawalPayoutRejectionRequest:
        if self.wallet_outcome == "user_rejected":
            if self.wallet_rejection_code != 300:
                raise ValueError("WITHDRAW_PAYOUT_EVIDENCE_INVALID")
        elif "wallet_rejection_code" in self.model_fields_set:
            raise ValueError("WITHDRAW_PAYOUT_EVIDENCE_INVALID")
        return self


class BonusAwardProcessRequest(BaseModel):
    """
    Запрос на выплату бонуса EFHC из bonus_awards.

    Для совместимости с outcome-service допускаем такой же
    payload подтверждения, как и у обычного approve path.
    """

    tx_hash: str | None = None
    payout_ref: str | None = Field(default=None, max_length=255)
    wallet_send_confirmed: bool = False
    wallet_provider: str | None = Field(default=None, max_length=64)
    sender_wallet_address: str | None = Field(
        default=None,
        max_length=255,
    )
    comment_override: str | None = Field(default=None, max_length=1500)
    comment_auto_translated: bool = False
    idempotency_key: str = Field(..., min_length=1, max_length=128)

    @field_validator("idempotency_key")
    def _v_idem(cls, v: str) -> str:
        """Валидация idempotency_key."""
        v = (v or "").strip()
        if not v:
            raise ValueError("idempotency_key обязателен")
        return v


# ======================================================================
# Admin payout pre-execution reservation
# ======================================================================

_PAYOUT_RESERVATION_PREFIX = "wpr2"
_LEGACY_PAYOUT_RESERVATION_PREFIX = "wpr1"
_PAYOUT_MESSAGE_PREFIX = "wpr3"
_NETWORK_SETTLEMENT_AUTHORITY = object()
_TONCONNECT_SETTLEMENT_AUTHORITY = object()
_PAYOUT_RECOVERY_SECONDS = 45 * 60


@dataclass(frozen=True, slots=True)
class _PayoutReservationContext:
    admin_global_id: int
    withdrawal_id: int
    sender_wallet_address: str | None = None
    legacy_wallet_binding_id: int | None = None
    external_message_hash: str | None = None


@dataclass(frozen=True, slots=True)
class _ReservedSender:
    wallet_address: str
    wallet_app: str | None = None


@dataclass(frozen=True, slots=True)
class _OriginalPayoutActor:
    (
        'Immutable reservation attribution, NOT current admin '
        'authority.'
    )

    id: int
    global_id: int
    role: str


def _normalize_payout_sender(value: str | None) -> str:
    if not str(value or "").strip():
        raise EfhcConflictError("ADMIN_PAYOUT_SENDER_WALLET_REQUIRED")
    try:
        return normalize_wallet_address(str(value))
    except InvalidWalletAddress as exc:
        raise EfhcConflictError(
            "ADMIN_PAYOUT_SENDER_WALLET_MISMATCH"
        ) from exc


def _build_payout_reservation_ref(
    *,
    admin_global_id: int,
    sender_wallet_address: str,
    withdrawal_id: int,
    token: str | None = None,
) -> str:
    token = token or secrets.token_hex(8)
    sender = _normalize_payout_sender(sender_wallet_address)
    return (
        f"{_PAYOUT_RESERVATION_PREFIX}:{int(admin_global_id)}:"
        f"{int(withdrawal_id)}:{sender}:{token}"
    )


def _payout_b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _payout_unb64(value: str, size: int) -> bytes:
    raw = base64.b64decode(
        value + "=" * (-len(value) % 4), altchars=b"-_", validate=True
    )
    if len(raw) != size or _payout_b64(raw) != value:
        raise ValueError("invalid payout reference")
    return raw


def _message_reservation_ref(
    reservation: _PayoutReservationContext, message_hash: str
) -> str:
    sender = _normalize_payout_sender(reservation.sender_wallet_address)
    chain, address = sender.split(":")
    header = (
        reservation.admin_global_id.to_bytes(8, "big")
        + reservation.withdrawal_id.to_bytes(8, "big")
        + int(chain).to_bytes(1, "big", signed=True)
        + bytes.fromhex(address)
    )
    return (
        f"""{_PAYOUT_MESSAGE_PREFIX}"""
        ':'
        f"""{_payout_b64(header)}"""
        ':'
        f"""{
            _payout_b64(bytes.fromhex(message_hash))
        }"""
    )


def _parse_payout_reservation_ref(
    value: str | None,
) -> _PayoutReservationContext | None:
    parts = str(value or "").strip().split(":")
    try:
        if len(parts) == 3 and parts[0] == _PAYOUT_MESSAGE_PREFIX:
            header = _payout_unb64(parts[1], 49)
            admin_id = int.from_bytes(header[:8], "big")
            withdrawal_id = int.from_bytes(header[8:16], "big")
            if min(admin_id, withdrawal_id) <= 0:
                return None
            sender = normalize_wallet_address(
                
                    f"""{
                        int.from_bytes(
                            header[16:17], 'big', signed=True
                        )
                    }"""
                    ':'
                    f"""{header[17:].hex()}"""
                
            )
            return _PayoutReservationContext(
                admin_global_id=admin_id,
                withdrawal_id=withdrawal_id,
                sender_wallet_address=sender,
                external_message_hash=_payout_unb64(parts[2], 32).hex(),
            )
        if (
            len(parts) == 5
            and parts[0] == _LEGACY_PAYOUT_RESERVATION_PREFIX
        ):
            admin_id, binding_id, withdrawal_id = map(int, parts[1:4])
            if (
                min(admin_id, binding_id, withdrawal_id) <= 0
                or not parts[4]
            ):
                return None
            return _PayoutReservationContext(
                admin_global_id=admin_id,
                withdrawal_id=withdrawal_id,
                legacy_wallet_binding_id=binding_id,
            )
        if len(parts) == 6 and parts[0] == _PAYOUT_RESERVATION_PREFIX:
            admin_id, withdrawal_id = map(int, parts[1:3])
            sender = normalize_wallet_address(f"{parts[3]}:{parts[4]}")
            if min(admin_id, withdrawal_id) <= 0 or not parts[5]:
                return None
            return _PayoutReservationContext(
                admin_global_id=admin_id,
                withdrawal_id=withdrawal_id,
                sender_wallet_address=sender,
            )
    except (TypeError, ValueError, InvalidWalletAddress):
        return None
    return None


async def _load_admin_wallet_binding(
    db: AsyncSession,
    *,
    admin: AdminUser | _OriginalPayoutActor,
    wallet_binding_id: int | None = None,
    require_primary: bool = True,
    require_active_verified: bool = True,
) -> Any:
    conditions = ["global_id = :global_id"]
    if require_active_verified:
        conditions.extend(["is_active = TRUE", "proof_verified = TRUE"])
    params: dict[str, Any] = {"global_id": int(admin.global_id)}
    if wallet_binding_id is not None:
        conditions.append("id = :wallet_id")
        params["wallet_id"] = int(wallet_binding_id)
    if require_primary:
        conditions.append("is_primary = TRUE")
    rows = (
        await crud.read_admin_wallet_binding(
            db, params, SCHEMA_CORE=SCHEMA_CORE, conditions=conditions
        )
    ).fetchall()
    if len(rows) != 1:
        raise EfhcConflictError(
            "ADMIN_PRIMARY_WALLET_AUTHORITY_REQUIRED"
        )
    return rows[0]


async def _resolve_reserved_sender(
    db: AsyncSession,
    *,
    admin: AdminUser | _OriginalPayoutActor,
    reservation: _PayoutReservationContext,
) -> _ReservedSender:
    if reservation.admin_global_id != int(admin.global_id):
        raise EfhcConflictError(
            "WITHDRAWAL_PAYOUT_RESERVED_BY_OTHER_CONTEXT"
        )
    if reservation.sender_wallet_address is not None:
        return _ReservedSender(reservation.sender_wallet_address)
    # Existing wpr1 claims are always recover-only, even when the
    # profile
    # binding later stops being primary. Never authorize another Send.
    binding = await _load_admin_wallet_binding(
        db,
        admin=admin,
        wallet_binding_id=reservation.legacy_wallet_binding_id,
        require_primary=False,
        require_active_verified=False,
    )
    return _ReservedSender(
        normalize_wallet_address(str(binding.wallet_address)),
        binding.wallet_app,
    )


def _assert_claimed_sender_matches_binding(
    claimed: str | None,
    *,
    binding_address: str,
) -> None:
    if not claimed:
        return
    try:
        canonical = normalize_wallet_address(str(claimed))
    except InvalidWalletAddress as exc:
        raise EfhcConflictError(
            "ADMIN_PAYOUT_SENDER_WALLET_MISMATCH"
        ) from exc
    if canonical != str(binding_address):
        raise EfhcConflictError("ADMIN_PAYOUT_SENDER_WALLET_MISMATCH")


# ======================================================================
# Сервис обработки выводов и бонусов
# ======================================================================


class WithdrawalsService:
    """Admin-сервис очередей: выводы и бонусы."""

    # --------------------------------------------------------------
    # БЛОК 1. Список заявок на вывод EFHC
    # --------------------------------------------------------------

    @staticmethod
    async def list_withdrawals(
        db: AsyncSession,
        filters: WithdrawalFilters,
    ) -> list[WithdrawalRecord]:
        """Вернуть заявки, принадлежащие только ``global_id``."""
        if filters.request_id is not None and filters.global_id is None:
            raise ValueError("GLOBAL_ID_REQUIRED_FOR_REQUEST")
        where = ["1=1"]
        params: dict[str, Any] = {
            "limit": filters.limit,
            "offset": filters.offset,
        }
        if filters.global_id is not None:
            where.append("w.global_id = :global_id")
            params["global_id"] = int(filters.global_id)
        if filters.request_id is not None:
            where.append("w.id = :request_id")
            params["request_id"] = int(filters.request_id)
        if filters.status is not None:
            where.append("w.status = :status")
            params["status"] = filters.status
        if filters.vip_only:
            where.append("u.is_vip = TRUE")
        order = "DESC" if filters.sort_desc else "ASC"
        items = await AdminCommonCrud.fetch_all(
            db,
            sql="\n".join(
                [
                    "SELECT w.id, w.global_id, w.amount, w.status,",
                    "       w.external_address, w.tx_hash,",
                    "       w.created_at, w.processed_at,",
                    (
                        "       w.error_message, (w.status = 'PENDING' "
                        'AND w.payout_ref IS NOT NULL) AS '
                        'payout_pending_confirmation,'
                    ),
                    "       COALESCE(u.is_vip, FALSE) AS is_vip",
                    "FROM " + SCHEMA_CORE + ".withdraw_requests w",
                    "JOIN " + SCHEMA_CORE + ".users u",
                    "  ON u.global_id = w.global_id",
                    f"WHERE {' AND '.join(where)}",
                    f"ORDER BY w.id {order}",
                    "LIMIT :limit OFFSET :offset",
                ]
            ),
            params=params,
        )
        out: list[WithdrawalRecord] = []
        for row in items:
            created = row.get("created_at")
            processed = row.get("processed_at")
            created_iso = getattr(created, "isoformat", None)
            processed_iso = getattr(processed, "isoformat", None)
            out.append(
                WithdrawalRecord(
                    id=int(row["id"]),
                    global_id=f"{int(row['global_id']):010d}",
                    amount_efhc=str(row["amount"]),
                    status=str(row["status"]),
                    external_address=row.get("external_address"),
                    tx_hash=row.get("tx_hash"),
                    created_at=(
                        created_iso()
                        if callable(created_iso)
                        else str(created)
                    ),
                    processed_at=(
                        processed_iso()
                        if callable(processed_iso)
                        else None
                    ),
                    error_message=row.get("error_message"),
                    is_vip=bool(row.get("is_vip")),
                    payout_pending_confirmation=bool(
                        row.get("payout_pending_confirmation")
                    ),
                    payout_asset="EFHC",
                    tonconnect_transport_kind="jetton_transfer",
                    jetton_master_address=(
                        str(
                            getattr(
                                S,
                                "EFHC_JETTON_MASTER_ADDRESS",
                                "",
                            )
                            or ""
                        )
                        or None
                    ),
                    jetton_decimals=int(
                        getattr(S, "EFHC_JETTON_DECIMALS", 8) or 8
                    ),
                    fee_message_ton_amount=(
                        str(
                            getattr(
                                S,
                                "JETTON_TRANSFER_FEE_NANO",
                                "",
                            )
                            or ""
                        )
                        or None
                    ),
                )
            )
        return out

    # --------------------------------------------------------------
    # БЛОК 2. Обработка заявки на вывод EFHC (approve / reject)
    # --------------------------------------------------------------

    @staticmethod
    async def reserve_payout_attempt(
        db: AsyncSession,
        *,
        withdrawal_id: int,
        req: WithdrawalPayoutReserveRequest,
        idempotency_key: str,
        admin: AdminUser,
    ) -> dict[str, Any]:
        (
            'Create the exclusive server reservation before wallet '
            'Send.\n\n        The reservation reuses the '
            'already-frozen UNIQUE\n        '
            '``processing_idempotency_key`` and ``payout_ref`` '
            'columns. A new\n        reservation response is the only '
            'response with ``safe_to_send=True``.\n        '
            'Recovered/replayed reservations are deliberately '
            'fail-closed because\n        backend v1 has no on-chain '
            'proof that a previous wallet Send did not\n        '
            'already happen.\n        '
        )
        RBAC.require_role(admin, AdminRole.MODERATOR)
        ik = str(idempotency_key or "").strip()
        if not ik:
            raise ValueError("idempotency_key обязателен")

        row = (
            await crud.lock_payout_reservation(
                db, {"wid": int(withdrawal_id)}, SCHEMA_CORE=SCHEMA_CORE
            )
        ).fetchone()
        if not row:
            raise ValueError("Заявка на вывод не найдена")
        if str(row.status) != WithdrawalStatus.PENDING:
            raise EfhcConflictError("withdrawal is not pending")
        if getattr(row, "cancel_requested_at", None) is not None:
            raise EfhcConflictError("WITHDRAWAL_CANCEL_REQUESTED")
        if not str(row.external_address or "").strip():
            raise EfhcConflictError(
                "WITHDRAWAL_RECIPIENT_ADDRESS_REQUIRED"
            )

        existing_ik = str(row.processing_idempotency_key or "").strip()
        existing_ref = str(row.payout_ref or "").strip()
        if not existing_ik and not existing_ref and row.tx_hash:
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_EVIDENCE_ALREADY_EXISTS"
            )
        if existing_ik or existing_ref:
            parsed = _parse_payout_reservation_ref(existing_ref)
            if (
                existing_ik == ik
                and parsed is not None
                and parsed.admin_global_id == int(admin.global_id)
                and parsed.withdrawal_id == int(withdrawal_id)
            ):
                binding = await _resolve_reserved_sender(
                    db,
                    admin=admin,
                    reservation=parsed,
                )
                _assert_claimed_sender_matches_binding(
                    req.sender_wallet_address,
                    binding_address=str(binding.wallet_address),
                )
                return {
                    "ok": True,
                    "status": WithdrawalStatus.PENDING,
                    "reserved": True,
                    "safe_to_send": False,
                    "recovered": True,
                    "request_id": int(withdrawal_id),
                    "idempotency_key": existing_ik,
                    "payout_ref": existing_ref,
                    "sender_wallet_address": str(
                        binding.wallet_address
                    ),
                    "wallet_provider": binding.wallet_app,
                    "recipient_external_address": str(
                        row.external_address
                    ),
                    "amount_efhc": format_decimal_str(
                        d8(row.amount),
                        EFHC_DECIMALS,
                    ),
                }
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_ALREADY_RESERVED"
            )

        # A retired attempt's request key is never fresh Send authority.
        # Its immutable reservation audit survives an explicit refusal.
        past = (
            await crud.read_payout_intent(
                db,
                {"target_id": str(withdrawal_id), "ik": ik},
                SCHEMA_ADMIN=SCHEMA_ADMIN,
            )
        ).fetchall()
        if past:
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_ATTEMPT_ALREADY_USED"
            )
        if not row.hold_done or row.refund_done:
            raise EfhcConflictError("WITHDRAWAL_PAYOUT_HOLD_REQUIRED")
        binding = _ReservedSender(
            _normalize_payout_sender(req.sender_wallet_address),
            req.wallet_provider,
        )
        if binding.wallet_address == _normalize_payout_sender(
            str(row.external_address)
        ):
            raise EfhcConflictError("WITHDRAWAL_SELF_PAYOUT_FORBIDDEN")
        # Global serialized allocation: the nonce is durable and never
        # reused,
        # including after a completed request or a signed-message ref
        # update.
        await crud.lock_payout_hash(
            db, {"tx_hash": "withdraw-payout-query-id"}
        )
        for _ in range(8):
            query_id = secrets.randbits(64)
            if (
                query_id
                and (
                    await crud.read_payout_nonce(
                        db,
                        {"query_id": str(query_id)},
                        SCHEMA_ADMIN=SCHEMA_ADMIN,
                    )
                ).scalar_one_or_none()
                is None
            ):
                break
        else:
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_NONCE_UNAVAILABLE"
            )
        issued_at = int(datetime.now(UTC).timestamp())
        valid_until = issued_at + 600
        payout_ref = _build_payout_reservation_ref(
            admin_global_id=int(admin.global_id),
            sender_wallet_address=binding.wallet_address,
            withdrawal_id=int(withdrawal_id),
            token=f"{query_id:016x}",
        )
        updated = await crud.write_payout_reservation(
            db,
            {
                "ik": ik,
                "payout_ref": payout_ref,
                "wid": int(withdrawal_id),
            },
            SCHEMA_CORE=SCHEMA_CORE,
        )
        if int(getattr(updated, "rowcount", 0) or 0) != 1:
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_RESERVATION_RACE"
            )
        await AdminLogger.write(
            db,
            actor_global_id=admin.global_id,
            admin_id=admin.id,
            action="WITHDRAWAL_PAYOUT_ATTEMPT_RESERVED",
            entity="withdrawal",
            entity_id=int(withdrawal_id),
            details=(
                
                    'payout_ref='
                    f"""{payout_ref}"""
                    '; sender_wallet='
                    f"""{binding.wallet_address}"""
                    '; recipient='
                    f"""{row.external_address}"""
                    '; amount='
                    f"""{
                        format_decimal_str(
                            d8(row.amount), EFHC_DECIMALS
                        )
                    }"""
                
            ),
            meta={
                "query_id": str(query_id),
                "issued_at": issued_at,
                "valid_until": valid_until,
                "idempotency_key": ik,
                "payout_ref": payout_ref,
                "actor_admin_id": admin.id,
                "actor_global_id": admin.global_id,
                "actor_role": admin.role,
                "sender": binding.wallet_address,
                "recipient": _normalize_payout_sender(
                    str(row.external_address)
                ),
                "master": _normalize_payout_sender(
                    S.EFHC_JETTON_MASTER_ADDRESS
                ),
                "amount": format_decimal_str(
                    d8(row.amount), EFHC_DECIMALS
                ),
            },
            required=True,
        )
        await db.commit()
        return {
            "ok": True,
            "status": WithdrawalStatus.PENDING,
            "reserved": True,
            "safe_to_send": True,
            "query_id": str(query_id),
            "valid_until": valid_until,
            "recovered": False,
            "request_id": int(withdrawal_id),
            "idempotency_key": ik,
            "payout_ref": payout_ref,
            "sender_wallet_address": str(binding.wallet_address),
            "wallet_provider": binding.wallet_app,
            "recipient_external_address": str(row.external_address),
            "amount_efhc": format_decimal_str(
                d8(row.amount), EFHC_DECIMALS
            ),
        }

    @staticmethod
    async def get_payout_reservation(
        db: AsyncSession,
        *,
        withdrawal_id: int,
        admin: AdminUser,
    ) -> dict[str, Any]:
        (
            'Return an existing reservation for the same Admin only.\n'
            '\n        Recovery never grants a new wallet Send '
            'authority. This is intentional\n        until an on-chain '
            'reconciliation layer can disambiguate a crash around\n    '
            '    the external wallet transport.\n        '
        )
        RBAC.require_role(admin, AdminRole.MODERATOR)
        row = (
            await crud.read_payout_reservation(
                db, {"wid": int(withdrawal_id)}, SCHEMA_CORE=SCHEMA_CORE
            )
        ).fetchone()
        if not row:
            raise ValueError("Заявка на вывод не найдена")
        ik = str(row.processing_idempotency_key or "").strip()
        payout_ref = str(row.payout_ref or "").strip()
        parsed = _parse_payout_reservation_ref(payout_ref)
        if not ik and not payout_ref and row.tx_hash:
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_EVIDENCE_ALREADY_EXISTS"
            )
        if not ik and not payout_ref:
            return {
                "ok": True,
                "status": str(row.status),
                "reserved": False,
                "safe_to_send": False,
                "recovered": False,
                "request_id": int(withdrawal_id),
            }
        if (
            parsed is None
            or parsed.admin_global_id != int(admin.global_id)
            or parsed.withdrawal_id != int(withdrawal_id)
        ):
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_RESERVED_BY_OTHER_CONTEXT"
            )
        binding = await _resolve_reserved_sender(
            db,
            admin=admin,
            reservation=parsed,
        )
        return {
            "ok": True,
            "status": str(row.status),
            "reserved": True,
            "safe_to_send": False,
            "recovered": True,
            "request_id": int(withdrawal_id),
            "idempotency_key": ik,
            "payout_ref": payout_ref,
            "external_message_hash": parsed.external_message_hash,
            "tx_hash": row.tx_hash,
            "sender_wallet_address": str(binding.wallet_address),
            "wallet_provider": binding.wallet_app,
            "recipient_external_address": str(
                row.external_address or ""
            ),
            "amount_efhc": format_decimal_str(
                d8(row.amount), EFHC_DECIMALS
            ),
        }

    @staticmethod
    async def reconcile_payout(
        db: AsyncSession,
        *,
        withdrawal_id: int,
        budget: ProviderPassBudget | None = None,
        provider_only: Provider | None = None,
    ) -> dict[str, Any]:
        (
            'Scheduler-only positive settlement, attributed to the '
            'original authorization.\n\n        No current admin '
            'session, wallet or role is required to record an\n        '
            'already-executed, exactly proven obligation. The '
            'immutable reservation\n        and required original '
            'audit authorize attribution, never another Send.\n        '
        )
        row = (
            await crud.read_payout_reservation(
                db, {"wid": withdrawal_id}, SCHEMA_CORE=SCHEMA_CORE
            )
        ).fetchone()
        if row is None:
            raise ValueError("Заявка на вывод не найдена")
        if row.status != WithdrawalStatus.PENDING:
            return {
                "ok": True,
                "status": str(row.status),
                "request_id": withdrawal_id,
            }
        ik, ref = (
            str(row.processing_idempotency_key or ""),
            str(row.payout_ref or ""),
        )
        parsed = _parse_payout_reservation_ref(ref)
        if not ik or parsed is None:
            return {
                "ok": True,
                "status": WithdrawalStatus.PENDING,
                "reserved": False,
            }
        if parsed.withdrawal_id != withdrawal_id:
            raise EfhcConflictError("WITHDRAWAL_PAYOUT_INTENT_MISMATCH")
        rows = (
            await crud.read_payout_intent(
                db,
                {"target_id": str(withdrawal_id), "ik": ik},
                SCHEMA_ADMIN=SCHEMA_ADMIN,
            )
        ).fetchall()
        if len(rows) > 1:
            raise EfhcConflictError("WITHDRAWAL_PAYOUT_INTENT_MISMATCH")
        intent = rows[0].intent if rows else None
        if not rows:
            rows = (
                await crud.read_legacy_payout_authority(
                    db,
                    {"target_id": str(withdrawal_id)},
                    SCHEMA_ADMIN=SCHEMA_ADMIN,
                )
            ).fetchall()
        if len(rows) != 1 or not isinstance(rows[0].details_json, dict):
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_ORIGINAL_AUTHORITY_REQUIRED"
            )
        audit = rows[0]
        details = audit.details_json
        if (
            intent is None
            and isinstance(details.get("meta"), dict)
            and details["meta"].get("query_id") is not None
        ):
            raise EfhcConflictError("WITHDRAWAL_PAYOUT_INTENT_MISMATCH")
        if (
            intent is None
            and getattr(row, "cancel_requested_at", None) is not None
            and not row.tx_hash
            and not parsed.external_message_hash
            and ref.startswith(("wpr1:", "wpr2:"))
        ):
            if provider_only == "tonapi":
                return {
                    "ok": True,
                    "status": WithdrawalStatus.PENDING,
                    "reserved": True,
                    "request_id": withdrawal_id,
                }
            # A historical claim has no immutable nonce/expiry. A legacy
            # self-payout
            # cannot satisfy the existing distinct-wallet payout
            # contract. Release only
            # a cancellation-marked invalid self claim with exact audit
            # and zero candidates
            # in the complete indexed review; never treat an index as
            # general absence proof.
            legacy = dict(
                part.split("=", 1)
                for part in str(details.get("details") or "").split(
                    "; "
                )
                if "=" in part
            )
            sender = _normalize_payout_sender(
                legacy.get("sender_wallet")
            )
            recipient = _normalize_payout_sender(
                str(row.external_address or "")
            )
            if (
                legacy.get("payout_ref") != ref
                or not sender
                or not recipient
                or _normalize_payout_sender(legacy.get("recipient"))
                != recipient
                or d8(legacy.get("amount")) != d8(row.amount)
                or not isinstance(audit.created_at, datetime)
            ):
                raise EfhcConflictError(
                    "WITHDRAWAL_LEGACY_REVIEW_AUTHORITY_REQUIRED"
                )
            amount_atomic = d8(row.amount) * (
                Decimal(10) ** EFHC_DECIMALS
            )
            issued_at = int(audit.created_at.timestamp())
            now = int(datetime.now(UTC).timestamp())
            cancellation_at = row.cancel_requested_at
            digest = hashlib.sha256(ref.encode()).hexdigest()
            review_key = f"payout.legacy.review.{withdrawal_id}"
            previous = (
                await progress_crud.read_ton_provider_progress(
                    db, review_key
                )
            ).scalar_one_or_none()
            await db.rollback()
            if previous is None:
                observed = await observe_legacy_payout_receiver(
                    sender=sender,
                    recipient=recipient,
                    amount_atomic=amount_atomic,
                    issued_at=issued_at,
                    now=now,
                    budget=budget,
                )
                result = {
                    "checked_at": now,
                    "request_id": withdrawal_id,
                    "reservation_digest": digest,
                    **observed,
                }
            else:
                try:
                    result = json.loads(previous)
                except (TypeError, ValueError):
                    result = None
            invalid_self = bool(
                sender == recipient
                and isinstance(result, dict)
                and result.get("self_payout") is True
                and result.get("request_id") == withdrawal_id
                and result.get("reservation_digest") == digest
                and type(result.get("checked_at")) is int
                and max(issued_at, int(cancellation_at.timestamp()))
                <= result["checked_at"]
                <= now
                and type(result.get("candidate_count")) is int
                and result["candidate_count"] == 0
                and result.get("candidate_hashes") == []
                and result.get("indexed_window_complete") is True
                and result.get("absence_proven") is False
            )
            if previous is None or invalid_self:
                current = (
                    await crud.lock_payout_evidence(
                        db, {"wid": withdrawal_id}
                    )
                ).fetchone()
                if (
                    current is None
                    or current.status != WithdrawalStatus.PENDING
                    or current.tx_hash
                    or not current.hold_done
                    or current.refund_done
                    or current.cancel_requested_at != cancellation_at
                    or str(current.payout_ref or "") != ref
                    or str(current.processing_idempotency_key or "")
                    != ik
                    or _normalize_payout_sender(
                        str(current.external_address or "")
                    )
                    != recipient
                    or d8(current.amount)
                    * (Decimal(10) ** EFHC_DECIMALS)
                    != amount_atomic
                ):
                    await db.rollback()
                    raise EfhcConflictError(
                        "WITHDRAWAL_PAYOUT_RESERVATION_RACE"
                    )
                if previous is None:
                    if not await (
                        progress_crud
                        .compare_set_ton_provider_progress
                    )(
                        db,
                        review_key,
                        None,
                        json.dumps(result, sort_keys=True),
                    ):
                        await db.rollback()
                        return {
                            "ok": True,
                            "status": WithdrawalStatus.PENDING,
                            "reserved": True,
                            "request_id": withdrawal_id,
                            "legacy_review": True,
                        }
                elif (
                    await progress_crud.read_ton_provider_progress(
                        db, review_key
                    )
                ).scalar_one_or_none() != previous:
                    await db.rollback()
                    raise EfhcConflictError(
                        "WITHDRAWAL_LEGACY_REVIEW_EVIDENCE_RACE"
                    )
                if invalid_self:
                    released = (
                        await crud.release_rejected_payout_attempt(
                            db,
                            {
                                "wid": withdrawal_id,
                                "ik": ik,
                                "ref": ref,
                            },
                            SCHEMA_CORE=SCHEMA_CORE,
                        )
                    )
                    if int(getattr(released, "rowcount", 0) or 0) != 1:
                        raise EfhcConflictError(
                            "WITHDRAWAL_PAYOUT_RESERVATION_RACE"
                        )
                    await AdminLogger.write(
                        db,
                        actor_global_id=audit.actor_global_id,
                        admin_id=audit.admin_id,
                        action="WITHDRAWAL_LEGACY_SELF_PAYOUT_RELEASED",
                        entity="withdrawal",
                        entity_id=withdrawal_id,
                        required=True,
                        meta={
                            "source": "scheduler",
                            "reason": (
                                'invalid_self_payout_no_external_delive'
                                'ry'
                            ),
                            "reservation_digest": digest,
                            "review": result,
                        },
                    )
                await db.commit()
                if previous is None and isinstance(result, dict):
                    logger.warning(
                        (
                            'legacy payout review recorded request=%s '
                            'candidate_count=%s absence_proven=false'
                        ),
                        withdrawal_id,
                        result["candidate_count"],
                    )
                if invalid_self:
                    logger.warning(
                        (
                            'legacy invalid self-payout reservation '
                            'released request=%s'
                        ),
                        withdrawal_id,
                    )
            # The existing scheduler finalizes and refunds a released
            # cancellation once.
            return {
                "ok": True,
                "status": WithdrawalStatus.PENDING,
                "reserved": not invalid_self,
                "request_id": withdrawal_id,
                "legacy_review": True,
            }
        actor_global_id = (
            audit.actor_global_id
            if audit.actor_global_id is not None
            else details.get("actor_global_id")
        )
        actor_id = (
            audit.admin_id
            if audit.admin_id is not None
            else details.get("admin_id_raw")
        )
        if (
            actor_global_id != parsed.admin_global_id
            or type(actor_id) is not int
            or not RBAC.is_original_payout_actor(
                actor_global_id, actor_id, modern=intent is not None
            )
        ):
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_ORIGINAL_AUTHORITY_REQUIRED"
            )
        if intent is not None and (
            not isinstance(intent, dict)
            or intent.get("actor_global_id") != actor_global_id
            or intent.get("actor_admin_id") != actor_id
            or intent.get("actor_role") != AdminRole.SUPERADMIN
        ):
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_ORIGINAL_AUTHORITY_REQUIRED"
            )
        admin = _OriginalPayoutActor(
            actor_id, actor_global_id, AdminRole.SUPERADMIN
        )
        binding = await _resolve_reserved_sender(
            db, admin=admin, reservation=parsed
        )
        sender, recipient = (
            binding.wallet_address,
            str(row.external_address or ""),
        )
        amount = d8(row.amount)
        amount_text = format_decimal_str(amount, EFHC_DECIMALS)
        nonce = None
        if intent is not None:
            if (
                intent.get("sender") != sender
                or intent.get("recipient")
                != _normalize_payout_sender(recipient)
                or intent.get("master")
                != _normalize_payout_sender(
                    S.EFHC_JETTON_MASTER_ADDRESS
                )
                or intent.get("amount") != amount_text
            ):
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_INTENT_MISMATCH"
                )
            nonce = int(intent["query_id"])
            original = _parse_payout_reservation_ref(
                intent["payout_ref"]
            )
            if (
                not 0 < nonce < 2**64
                or original is None
                or original.admin_global_id != admin.global_id
                or original.withdrawal_id != withdrawal_id
                or original.sender_wallet_address != sender
                or intent["payout_ref"].rsplit(":", 1)[-1]
                != f"{nonce:016x}"
                or (
                    not parsed.external_message_hash
                    and intent["payout_ref"] != ref
                )
            ):
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_INTENT_MISMATCH"
                )
        else:
            # Historical required reservation audit had a fixed details
            # format,
            # no nonce/expiry. It can still establish original
            # attribution for
            # signed-message/tx evidence, never authorize a new Send.
            legacy = dict(
                part.split("=", 1)
                for part in str(details.get("details") or "").split(
                    "; "
                )
                if "=" in part
            )
            original = _parse_payout_reservation_ref(
                legacy.get("payout_ref")
            )
            if (
                original is None
                or original.admin_global_id != admin.global_id
                or original.withdrawal_id != withdrawal_id
                or _normalize_payout_sender(legacy.get("sender_wallet"))
                != sender
                or _normalize_payout_sender(legacy.get("recipient"))
                != _normalize_payout_sender(recipient)
                or legacy.get("amount") != amount_text
                or (
                    original.sender_wallet_address is not None
                    and original.sender_wallet_address != sender
                )
            ):
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_ORIGINAL_AUTHORITY_REQUIRED"
                )
        reservation = {
            "ok": True,
            "status": WithdrawalStatus.PENDING,
            "reserved": True,
            "safe_to_send": False,
            "payout_ref": ref,
            "idempotency_key": ik,
            "external_message_hash": parsed.external_message_hash,
            "tx_hash": row.tx_hash,
        }
        progress_key = (
            f"payout.chain.progress.{withdrawal_id}.{nonce}"
            if nonce is not None
            else None
        )
        previous_progress = (
            (
                await progress_crud.read_ton_provider_progress(
                    db, progress_key
                )
            ).scalar_one_or_none()
            if progress_key
            else None
        )
        checkpoint = None
        persisted_hash = reservation.get("tx_hash")
        commitment = reservation.get("external_message_hash")
        legacy_receipt_authorized = False
        if nonce is None and persisted_hash and not commitment:
            receipts = (
                await crud.read_legacy_payout_receipt_audit(
                    db,
                    {"target_id": str(withdrawal_id)},
                    SCHEMA_ADMIN=SCHEMA_ADMIN,
                )
            ).fetchall()
            for receipt_audit in receipts:
                payload = receipt_audit.details_json
                if not isinstance(payload, dict):
                    continue
                historical = dict(
                    part.split("=", 1)
                    for part in str(payload.get("details") or "").split(
                        "; "
                    )
                    if "=" in part
                )
                actor = (
                    receipt_audit.actor_global_id
                    if receipt_audit.actor_global_id is not None
                    else payload.get("actor_global_id")
                )
                if (
                    actor == admin.global_id
                    and historical.get("payout_ref") == ref
                    and historical.get("tx_hash") == persisted_hash
                ):
                    legacy_receipt_authorized = True
        await (
            db.rollback()
        )  # release the read snapshot before network IO
        tx_hash = None
        now = int(datetime.now(UTC).timestamp())
        expired = bool(
            intent is not None
            and nonce is not None
            and not commitment
            and not persisted_hash
            and now
            >= int(intent["issued_at"]) + _PAYOUT_RECOVERY_SECONDS
        )
        if legacy_receipt_authorized:
            if provider_only is None:
                await _verify_withdrawal_tx_onchain(
                    tx_hash=str(persisted_hash),
                    recipient_address=recipient,
                    amount_efhc=amount,
                    expected_sender=sender,
                    budget=budget,
                )
            else:
                await _verify_withdrawal_tx_onchain(
                    tx_hash=str(persisted_hash),
                    recipient_address=recipient,
                    amount_efhc=amount,
                    expected_sender=sender,
                    budget=budget,
                    provider_only=provider_only,
                )
            tx_hash = persisted_hash
        if not tx_hash:
            if reservation.get("external_message_hash"):
                try:
                    resolve_external = resolve_external_payout_receiver
                    if provider_only is None:
                        tx_hash = await resolve_external(
                            message_hash=reservation[
                                "external_message_hash"
                            ],
                            sender=sender,
                            recipient=recipient,
                            amount_atomic=amount
                            * (Decimal(10) ** EFHC_DECIMALS),
                            query_id=nonce,
                            budget=budget,
                        )
                    else:
                        tx_hash = await resolve_external(
                            message_hash=reservation[
                                "external_message_hash"
                            ],
                            sender=sender,
                            recipient=recipient,
                            amount_atomic=amount
                            * (Decimal(10) ** EFHC_DECIMALS),
                            query_id=nonce,
                            budget=budget,
                            provider_only=provider_only,
                        )
                except Exception:
                    if nonce is None:
                        raise
            if not tx_hash and provider_only == "tonapi":
                # Historical receiver/sender discovery is Center-only.
                # Do not call it, persist expiry, or claim absence while
                # this job owns the TonAPI lease.
                return reservation
            if not tx_hash and nonce is not None and intent is not None:
                try:
                    (
                        checkpoint,
                        discovered,
                    ) = await discover_reserved_payout_receiver(
                        sender=sender,
                        recipient=recipient,
                        amount_atomic=amount
                        * (Decimal(10) ** EFHC_DECIMALS),
                        query_id=nonce,
                        issued_at=int(intent["issued_at"]),
                        valid_until=int(intent["valid_until"]),
                        now=now,
                        progress=json.loads(previous_progress)
                        if previous_progress is not None
                        else None,
                        budget=budget,
                    )
                    if discovered is not None:
                        tx_hash, discovered_commitment = discovered
                        commitment = discovered_commitment or commitment
                except Exception as exc:
                    if not expired:
                        raise
                    logger.warning(
                        "payout expiry network check unavailable (%s)",
                        type(exc).__name__,
                    )
            if not tx_hash and checkpoint is None and not expired:
                return reservation
        # Every path must match the exclusive still-held claim again
        # AFTER
        # network work; no proof from a stale reservation can settle
        # another.
        current = (
            await crud.lock_payout_evidence(db, {"wid": withdrawal_id})
        ).fetchone()
        if (
            not current
            or current.status != WithdrawalStatus.PENDING
            or (nonce is not None and not current.hold_done)
            or current.refund_done
            or str(current.payout_ref or "") != ref
            or str(current.processing_idempotency_key or "") != ik
            or d8(current.amount) != amount
            or str(current.external_address or "") != recipient
        ):
            await db.rollback()
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_RESERVATION_RACE"
            )
        if not tx_hash:
            if (
                expired
                and intent is not None
                and progress_key is not None
                and not current.tx_hash
            ):
                # Absence requires continuous finalized sender history
                # through
                # the exact signed request's validity, not an empty
                # index page.
                covered = (
                    checkpoint.get("covered") if checkpoint else None
                )
                verified_absence = bool(
                    checkpoint
                    and covered
                    and checkpoint.get("anchor") is None
                    and checkpoint.get("cursor") is None
                    and checkpoint.get("candidates") == []
                    and int(covered[5]) >= int(intent["valid_until"])
                )
                if verified_absence:
                    released = (
                        await crud.release_rejected_payout_attempt(
                            db,
                            {
                                "wid": withdrawal_id,
                                "ik": ik,
                                "ref": ref,
                            },
                            SCHEMA_CORE=SCHEMA_CORE,
                        )
                    )
                    if int(getattr(released, "rowcount", 0) or 0) != 1:
                        raise EfhcConflictError(
                            "WITHDRAWAL_PAYOUT_RESERVATION_RACE"
                        )
                    await crud.delete_payout_progress(db, progress_key)
                elif checkpoint is not None:
                    encoded = json.dumps(
                        checkpoint,
                        sort_keys=True,
                        separators=(",", ":"),
                        allow_nan=False,
                    )
                    if len(encoded) > 2048:
                        raise EfhcConflictError(
                            "WITHDRAWAL_PAYOUT_PROGRESS_TOO_LARGE"
                        )
                    if (
                        encoded != previous_progress
                        and not await (
                            progress_crud
                            .compare_set_ton_provider_progress
                        )(
                            db, progress_key, previous_progress, encoded
                        )
                    ):
                        await db.rollback()
                        return reservation
                await AdminLogger.write(
                    db,
                    actor_global_id=admin.global_id,
                    admin_id=admin.id,
                    action="WITHDRAWAL_PAYOUT_RECONCILIATION_EXPIRED",
                    entity="withdrawal",
                    entity_id=withdrawal_id,
                    meta={
                        "idempotency_key": ik,
                        "payout_ref": ref,
                        "query_id": str(nonce),
                        "released": verified_absence,
                    },
                    required=True,
                )
                await db.commit()
                return {
                    **reservation,
                    "reserved": not verified_absence,
                    "payout_ref": None if verified_absence else ref,
                }
            if (
                str(current.tx_hash or "") != str(persisted_hash or "")
                or progress_key is None
                or checkpoint is None
            ):
                await db.rollback()
                return reservation
            encoded = json.dumps(
                checkpoint,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            if len(encoded) > 2048:
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_PROGRESS_TOO_LARGE"
                )
            if (
                encoded != previous_progress
                and not await (
                    progress_crud
                    .compare_set_ton_provider_progress
                )(
                    db, progress_key, previous_progress, encoded
                )
            ):
                await db.rollback()
                return reservation
            await db.commit()
            return reservation
        if (
            current.tx_hash
            and tx_hash_identity(str(current.tx_hash))[0]
            != tx_hash_identity(str(tx_hash))[0]
        ):
            raise EfhcConflictError("WITHDRAWAL_TX_EVIDENCE_MISMATCH")
        if current.tx_hash:
            tx_hash = str(
                current.tx_hash
            )  # preserve the immutable stored spelling
        if (
            nonce is not None
            and commitment
            and commitment != reservation.get("external_message_hash")
            and not current.tx_hash
        ):
            parsed = _parse_payout_reservation_ref(ref)
            if parsed is None:
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_INTENT_MISMATCH"
                )
            verified_ref = _message_reservation_ref(parsed, commitment)
            await crud.lock_payout_hash(
                db, {"tx_hash": f"payout-message:{commitment}"}
            )
            duplicate = (
                await crud.read_conflicting_payout_external_message(
                    db,
                    {
                        "wid": withdrawal_id,
                        "suffix": (
                            ':'
                            f"""{
                                _payout_b64(bytes.fromhex(commitment))
                            }"""
                        ),
                    },
                )
            ).scalar_one_or_none()
            if duplicate is not None:
                raise EfhcConflictError(
                    "WITHDRAWAL_EXTERNAL_MESSAGE_ALREADY_USED"
                )
            bound = await crud.bind_payout_external_message(
                db,
                {
                    "wid": withdrawal_id,
                    "previous_ref": ref,
                    "updated_ref": verified_ref,
                    "ik": ik,
                },
            )
            if int(getattr(bound, "rowcount", 0) or 0) != 1:
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_RESERVATION_RACE"
                )
            ref = verified_ref
        await _claim_withdrawal_tx_hash(
            db, withdrawal_id=withdrawal_id, tx_hash=str(tx_hash)
        )
        await crud.write_payout_evidence(
            db,
            {
                "wid": withdrawal_id,
                "payout_ref": ref,
                "tx_hash": tx_hash,
            },
        )
        await AdminLogger.write(
            db,
            actor_global_id=admin.global_id,
            admin_id=admin.id,
            action="WITHDRAWAL_PAYOUT_NETWORK_RECONCILED",
            entity="withdrawal",
            entity_id=withdrawal_id,
            meta={
                "source": "scheduler_network_reconciliation",
                "original_actor_global_id": admin.global_id,
                "original_admin_id": admin.id,
                "tx_hash": tx_hash,
                "payout_ref": ref,
                "previous_ref": reservation["payout_ref"],
                "external_message_hash": commitment,
                "query_id": str(nonce) if nonce is not None else None,
            },
            required=True,
        )
        if progress_key is not None:
            await crud.delete_payout_progress(db, progress_key)
        # Use the existing finalizer and its financial, uniqueness, role
        # and
        # notification guards. A successful finalizer commits both
        # evidence and PAID.
        return await WithdrawalsService._finalize_network_payout(
            db,
            withdrawal_id=withdrawal_id,
            req=WithdrawalApproveRequest(
                idempotency_key=ik,
                payout_ref=ref,
                tx_hash=str(tx_hash),
                wallet_send_confirmed=True,
                sender_wallet_address=sender,
                confirmation_mode="wallet_send",
            ),
            admin=admin,
            authority=_NETWORK_SETTLEMENT_AUTHORITY,
        )

    @staticmethod
    async def _finalize_network_payout(
        db: AsyncSession,
        *,
        withdrawal_id: int,
        req: WithdrawalApproveRequest,
        admin: _OriginalPayoutActor,
        authority: object,
    ) -> dict[str, Any]:
        (
            '\n        Internal scheduler finalizer for exact verified '
            'EFHC network evidence.\n\n          • Only the verified '
            'wallet-send settlement path is available.\n          • '
            'Холдинг и required Admin audit сохраняются атомарно с '
            'PAID.\n          • В случае ошибки:\n              - '
            'статус заявки остаётся PENDING,\n              - '
            'error_message заполняется,\n              - исключение '
            'прокидывается наверх в «дружелюбном» виде.\n\n        '
            'RBAC:\n          • Минимум MODERATOR.\n        '
        )
        if authority not in (
            _NETWORK_SETTLEMENT_AUTHORITY,
            _TONCONNECT_SETTLEMENT_AUTHORITY,
        ):
            raise EfhcConflictError(
                "WITHDRAWAL_SCHEDULER_CONFIRMATION_ONLY"
            )
        wallet_response = authority is _TONCONNECT_SETTLEMENT_AUTHORITY
        if (
            admin.role != AdminRole.SUPERADMIN
            or not RBAC.is_original_payout_actor(
                admin.global_id, admin.id, modern=True
            )
        ):
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_ORIGINAL_AUTHORITY_REQUIRED"
            )
        if not req.idempotency_key.strip():
            raise ValueError("idempotency_key обязателен")

        # Берём заявку под лок (FOR UPDATE), чтобы не было гонки.
        r: Result = await crud.lock_withdrawal_for_payment(
            db, {"wid": withdrawal_id}
        )
        row = r.fetchone()
        if not row:
            raise ValueError("Заявка на вывод не найдена")

        final_statuses = (
            WithdrawalStatus.PAID,
            WithdrawalStatus.REJECTED,
            WithdrawalStatus.CANCELED,
        )
        processing_ik = str(row.processing_idempotency_key or "")
        if row.status in final_statuses:
            if (
                row.status == WithdrawalStatus.PAID
                and processing_ik == req.idempotency_key
            ):
                return {
                    "ok": True,
                    "status": WithdrawalStatus.PAID,
                    "idempotency_key": req.idempotency_key,
                    "tx_hash": row.tx_hash,
                }
            logger.info(
                "approve_withdrawal: withdrawal_id=%s final=%s",
                withdrawal_id,
                row.status,
            )
            raise EfhcConflictError("already processed")

        # processing_idempotency_key may now be the pre-execution payout
        # reservation key. The same reserved key is allowed to continue
        # into
        # finalization; any different key remains fail-closed.
        reserved_ref = _parse_payout_reservation_ref(row.payout_ref)
        reserved_same_context = bool(
            reserved_ref
            and reserved_ref.admin_global_id == int(admin.global_id)
            and reserved_ref.withdrawal_id == int(withdrawal_id)
        )
        if processing_ik:
            if processing_ik != req.idempotency_key:
                raise EfhcConflictError(
                    "already processing with another key"
                )
            if not reserved_same_context:
                # Legacy same-key replay without a pre-execution
                # reservation.
                logger.info(
                    "approve_withdrawal: legacy idem=%s wid=%s",
                    req.idempotency_key,
                    withdrawal_id,
                )
                return {
                    "ok": True,
                    "status": str(row.status),
                    "idempotency_key": req.idempotency_key,
                    "tx_hash": row.tx_hash,
                }

        if (
            req.confirmation_mode != "wallet_send"
            or not req.wallet_send_confirmed
        ):
            raise EfhcConflictError(
                "WITHDRAWAL_SCHEDULER_CONFIRMATION_ONLY"
            )
        mode = "wallet_send"
        manual_reason = ""
        persisted_payout_ref = str(row.payout_ref or "").strip()
        persisted_tx_hash = str(row.tx_hash or "").strip()
        if mode == "wallet_send":
            if not req.wallet_send_confirmed:
                raise ValueError(
                    "WITHDRAWAL_WALLET_SEND_CONFIRMATION_REQUIRED"
                )
            if (
                not processing_ik
                or processing_ik != req.idempotency_key
            ):
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_RESERVATION_REQUIRED"
                )
            if not reserved_same_context or reserved_ref is None:
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_RESERVATION_REQUIRED"
                )
            if (
                str(req.payout_ref or "").strip()
                != persisted_payout_ref
            ):
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_REFERENCE_MISMATCH"
                )
            if wallet_response:
                if not reserved_ref.external_message_hash:
                    raise EfhcConflictError(
                        "WITHDRAWAL_EXTERNAL_MESSAGE_REQUIRED"
                    )
            elif not persisted_tx_hash:
                raise EfhcConflictError(
                    "WITHDRAWAL_ONCHAIN_EVIDENCE_REQUIRED"
                )
            if (
                req.tx_hash
                and _normalize_withdraw_tx_hash(req.tx_hash)
                != persisted_tx_hash
            ):
                raise EfhcConflictError(
                    "WITHDRAWAL_TX_EVIDENCE_MISMATCH"
                )
            binding = await _resolve_reserved_sender(
                db,
                admin=admin,
                reservation=reserved_ref,
            )
            _assert_claimed_sender_matches_binding(
                req.sender_wallet_address,
                binding_address=str(binding.wallet_address),
            )
            if not req.sender_wallet_address:
                raise EfhcConflictError(
                    "ADMIN_PAYOUT_SENDER_WALLET_REQUIRED"
                )
            await AdminLogger.write(
                db,
                actor_global_id=admin.global_id,
                admin_id=admin.id,
                action="WITHDRAWAL_WALLET_SEND_CONFIRMED",
                entity="withdrawal",
                entity_id=withdrawal_id,
                details=(
                    
                        'payout_ref='
                        f"""{persisted_payout_ref}"""
                        '; sender_wallet='
                        f"""{binding.wallet_address}"""
                        '; wallet_provider='
                        f"""{
                            req.wallet_provider
                            or binding.wallet_app
                            or ''
                        }"""
                        '; tx_hash='
                        f"""{req.tx_hash or persisted_tx_hash}"""
                        '; confirmation_source='
                        f"""{
                            'tonconnect_response'
                            if wallet_response
                            else 'network_receipt'
                        }"""
                    
                ),
                required=True,
            )

        tg_id = int(row.tg_id) if row.tg_id is not None else None
        amount = d8(row.amount)
        # Если холд не был сделан — пытаемся восстановить.
        if not bool(row.hold_done):
            try:
                await debit_user_to_bank_nocommit(
                    db,
                    global_id=int(row.global_id),
                    amount=amount,
                    reason="withdraw_hold",
                    idempotency_key=f"{str(row.idempotency_key)}:hold",
                    meta={
                        "admin_id": admin.id,
                        "admin_role": admin.role,
                        "withdrawal_id": withdrawal_id,
                        "source": "withdraw_request_repair",
                    },
                )
                res = await crud.mark_hold_done(
                    db, {"wid": withdrawal_id}
                )
                if int(getattr(res, "rowcount", 0) or 0) == 0:
                    raise RuntimeError(
                        "withdraw hold repair marker race"
                    )
            except Exception as e:
                err_text = f"{type(e).__name__}: {e}"
                res = await crud.write_payout_error(
                    db,
                    {
                        "ik": req.idempotency_key,
                        "err": err_text[:500],
                        "wid": withdrawal_id,
                    },
                )
                if getattr(res, "rowcount", 0) == 0:
                    logger.warning(
                        (
                            "withdraw error update skipped "
                            "(not PENDING): wid=%s"
                        ),
                        withdrawal_id,
                    )
                await AdminLogger.write(
                    db,
                    actor_global_id=admin.global_id,
                    admin_id=admin.id,
                    action="WITHDRAWAL_ERROR",
                    entity="withdraw_request",
                    entity_id=withdrawal_id,
                    details=err_text,
                )
                msg = f"Не удалось выполнить холд по заявке: {err_text}"
                raise ValueError(msg) from e

        # Помечаем заявку как PAID.
        r_paid: Result = await crud.mark_paid(
            db,
            {
                "ik": req.idempotency_key,
                "txh": req.tx_hash,
                "pref": req.payout_ref,
                "wid": withdrawal_id,
            },
        )
        if int(getattr(r_paid, "rowcount", 0) or 0) == 0:
            await AdminLogger.write(
                db,
                actor_global_id=admin.global_id,
                admin_id=admin.id,
                action="WITHDRAWAL_PAID_FORBIDDEN",
                entity="withdrawal",
                entity_id=withdrawal_id,
                details="transition forbidden",
            )
            raise ValueError("Переход запрещён")

        amount_s = format_decimal_str(amount, EFHC_DECIMALS)
        details = (
            
                'telegram_recipient='
                f"""{tg_id}"""
                '; amount='
                f"""{amount_s}"""
                '; tx_hash='
                f"""{req.tx_hash or ''}"""
                '; payout_ref='
                f"""{req.payout_ref or ''}"""
                '; wallet_send_confirmed='
                f"""{req.wallet_send_confirmed}"""
                '; wallet_provider='
                f"""{req.wallet_provider or ''}"""
                '; sender_wallet='
                f"""{req.sender_wallet_address or ''}"""
                '; confirmation_mode='
                f"""{mode}"""
                '; confirmation_source='
                f"""{
                    'tonconnect_response'
                    if wallet_response
                    else 'network_receipt'
                }"""
                '; manual_reason='
                f"""{manual_reason if mode == 'manual' else ''}"""
            
        )
        await AdminLogger.write(
            db,
            actor_global_id=admin.global_id,
            admin_id=admin.id,
            action="WITHDRAWAL_PAID",
            entity="withdrawal",
            entity_id=withdrawal_id,
            details=details,
            required=True,
        )

        message = (
            
                'Выплачен вывод # '
                f"""{withdrawal_id}"""
                ' пользователю с Global ID '
                f"""{int(row.global_id):010d}"""
                ' на сумму '
                f"""{amount_s}"""
                ' EFHC'
            
        )
        payload = {
            "withdrawal_id": withdrawal_id,
            "global_id": f"{int(row.global_id):010d}",
            "amount": amount_s,
            "tx_hash": req.tx_hash or "",
            "payout_ref": req.payout_ref or "",
            "wallet_send_confirmed": bool(req.wallet_send_confirmed),
            "wallet_provider": req.wallet_provider or "",
            "sender_wallet_address": req.sender_wallet_address or "",
            "confirmation_mode": mode,
            "confirmation_source": "tonconnect_response"
            if wallet_response
            else "network_receipt",
            "manual_reason": manual_reason if mode == "manual" else "",
        }
        outcome_bundle = await build_withdraw_outcome_bundle(
            db,
            request_id=withdrawal_id,
            tg_id=tg_id,
            global_id=int(row.global_id),
            outcome_kind="success",
            manual_comment=req.comment_override,
            auto_translated=bool(req.comment_auto_translated),
        )
        outcome_bundle.metadata.update(
            {
                "status": WithdrawalStatus.PAID,
                "amount": amount_s,
                (
                    'external_message_hash'
                ): reserved_ref.external_message_hash
                if reserved_ref
                else None,
                "tx_hash": req.tx_hash or "",
                "payout_ref": req.payout_ref or "",
                "wallet_send_confirmed": bool(
                    req.wallet_send_confirmed
                ),
                "wallet_provider": req.wallet_provider or "",
                "sender_wallet_address": (
                    req.sender_wallet_address or ""
                ),
                "confirmation_mode": mode,
                "confirmation_source": "tonconnect_response"
                if wallet_response
                else "network_receipt",
                "manual_reason": (
                    manual_reason if mode == "manual" else ""
                ),
                "telegram_delivery": "pending",
            }
        )
        await save_withdraw_outcome_event(
            db,
            bundle=outcome_bundle,
        )
        payload_json = json.dumps(payload, ensure_ascii=False)
        notification_id = await AdminNotifier.notify_generic(
            db,
            event="WITHDRAWAL_PAID",
            message=message,
            payload_json=payload_json,
            send_telegram=False,
        )
        await db.commit()
        await _deliver_withdraw_notifications_after_commit(
            db,
            bundle=outcome_bundle,
            notification_id=notification_id,
            event="WITHDRAWAL_PAID",
            message=message,
        )

        return {
            "ok": True,
            "status": WithdrawalStatus.PAID,
            "idempotency_key": req.idempotency_key,
            "tx_hash": req.tx_hash,
            "payout_ref": req.payout_ref,
            "wallet_send_confirmed": bool(req.wallet_send_confirmed),
            "wallet_provider": req.wallet_provider,
            "sender_wallet_address": req.sender_wallet_address,
            "confirmation_mode": mode,
            "outcome": {
                "request_id": outcome_bundle.request_id,
                "global_id": f"{int(outcome_bundle.global_id):010d}",
                "outcome_kind": outcome_bundle.outcome_kind,
                "locale": outcome_bundle.locale,
                "comment": {
                    "text": outcome_bundle.comment.text,
                    "template_key": outcome_bundle.comment.template_key,
                    "source": outcome_bundle.comment.source,
                    "locale": outcome_bundle.comment.locale,
                    "manual_override_used": (
                        outcome_bundle.comment.manual_override_used
                    ),
                    "auto_translated": (
                        outcome_bundle.comment.auto_translated
                    ),
                },
                "promo": (
                    None
                    if outcome_bundle.promo is None
                    else {
                        "enabled": outcome_bundle.promo.enabled,
                        "key": outcome_bundle.promo.key,
                        "title": outcome_bundle.promo.title,
                        "body": outcome_bundle.promo.body,
                        "cta_label": outcome_bundle.promo.cta_label,
                        "cta_url": outcome_bundle.promo.cta_url,
                        "source": outcome_bundle.promo.source,
                    }
                ),
                "top_zone_enabled": bool(outcome_bundle.promo),
                "metadata": outcome_bundle.metadata,
            },
        }

    @staticmethod
    async def record_payout_rejection(
        db: AsyncSession,
        *,
        withdrawal_id: int,
        req: WithdrawalPayoutRejectionRequest,
        admin: AdminUser,
    ) -> dict[str, Any]:
        (
            'Release the exact unsigned attempt on refusal or proven '
            'non-dispatch.\n\n        Admin authorization and '
            'immutable intent bind the client attestation.\n        No '
            'absence-of-chain-evidence, expiry, generic post-dispatch '
            'error or\n        historical claim can cause release.\n   '
            '     '
        )
        RBAC.require_role(admin, AdminRole.MODERATOR)
        row = (
            await crud.lock_payout_evidence(db, {"wid": withdrawal_id})
        ).fetchone()
        if not row or row.status != WithdrawalStatus.PENDING:
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_RESERVATION_REQUIRED"
            )
        ref, ik = (
            str(row.payout_ref or ""),
            str(row.processing_idempotency_key or ""),
        )
        parsed = _parse_payout_reservation_ref(ref)
        nonce = int(req.query_id)
        if (
            not 0 < nonce < 2**64
            or not ref
            or not ik
            or ref != req.payout_ref
            or ik != req.idempotency_key
            or parsed is None
            or parsed.sender_wallet_address is None
            or parsed.external_message_hash is not None
            or row.tx_hash
            or parsed.admin_global_id != admin.global_id
            or parsed.withdrawal_id != withdrawal_id
            or not RBAC.is_superadmin(admin)
            or not row.hold_done
            or row.refund_done
            or not ref.startswith(f"{_PAYOUT_RESERVATION_PREFIX}:")
            or ref.rsplit(":", 1)[-1] != f"{nonce:016x}"
        ):
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_REJECTION_NOT_CURRENT"
            )
        sender = _normalize_payout_sender(req.sender_wallet_address)
        if sender != parsed.sender_wallet_address:
            raise EfhcConflictError(
                "ADMIN_PAYOUT_SENDER_WALLET_MISMATCH"
            )
        rows = (
            await crud.read_payout_intent(
                db,
                {"target_id": str(withdrawal_id), "ik": ik},
                SCHEMA_ADMIN=SCHEMA_ADMIN,
            )
        ).fetchall()
        if len(rows) != 1 or not isinstance(rows[0].details_json, dict):
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_ORIGINAL_AUTHORITY_REQUIRED"
            )
        audit = rows[0]
        intent, details = audit.intent, audit.details_json
        actor_global_id = (
            audit.actor_global_id
            if audit.actor_global_id is not None
            else details.get("actor_global_id")
        )
        actor_id = (
            audit.admin_id
            if audit.admin_id is not None
            else details.get("admin_id_raw")
        )
        if (
            not isinstance(intent, dict)
            or actor_global_id != admin.global_id
            or actor_id != admin.id
            or intent.get("actor_admin_id") != admin.id
            or intent.get("actor_global_id") != admin.global_id
            or intent.get("actor_role") != AdminRole.SUPERADMIN
            or intent.get("idempotency_key") != ik
            or intent.get("payout_ref") != ref
            or intent.get("query_id") != req.query_id
            or intent.get("sender") != sender
            or intent.get("recipient")
            != _normalize_payout_sender(str(row.external_address or ""))
            or intent.get("master")
            != _normalize_payout_sender(S.EFHC_JETTON_MASTER_ADDRESS)
            or intent.get("amount")
            != format_decimal_str(d8(row.amount), EFHC_DECIMALS)
            or type(intent.get("issued_at")) is not int
            or type(intent.get("valid_until")) is not int
            or not 0 < intent["issued_at"] < intent["valid_until"]
        ):
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_ORIGINAL_AUTHORITY_REQUIRED"
            )
        # If the existing scheduler has already located a possible
        # signed
        # command, do not discard it even if the browser now claims
        # refusal.
        progress_key = f"payout.chain.progress.{withdrawal_id}.{nonce}"
        progress = (
            await progress_crud.read_ton_provider_progress(
                db, progress_key
            )
        ).scalar_one_or_none()
        if progress is not None:
            try:
                checkpoint = json.loads(progress)
            except (TypeError, ValueError) as exc:
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_REJECTION_EVIDENCE_CONFLICT"
                ) from exc
            if (
                not isinstance(checkpoint, dict)
                or checkpoint.get("candidates") != []
            ):
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_REJECTION_EVIDENCE_CONFLICT"
                )
        released = await crud.release_rejected_payout_attempt(
            db,
            {"wid": withdrawal_id, "ik": ik, "ref": ref},
            SCHEMA_CORE=SCHEMA_CORE,
        )
        if int(getattr(released, "rowcount", 0) or 0) != 1:
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_RESERVATION_RACE"
            )
        wallet_refusal = req.wallet_outcome == "user_rejected"
        outcome_meta = (
            {
                "wallet_rejection_code": 300,
                "source": "tonconnect_admin_client",
            }
            if wallet_refusal
            else {
                "wallet_outcome": "client_not_dispatched",
                "source": "admin_client_pre_dispatch",
            }
        )
        await AdminLogger.write(
            db,
            actor_global_id=admin.global_id,
            admin_id=admin.id,
            action="WITHDRAWAL_PAYOUT_ATTEMPT_REJECTED"
            if wallet_refusal
            else "WITHDRAWAL_PAYOUT_CLIENT_NOT_DISPATCHED",
            entity="withdrawal",
            entity_id=withdrawal_id,
            meta={
                "query_id": req.query_id,
                "idempotency_key": ik,
                "payout_ref": ref,
                **outcome_meta,
            },
            required=True,
        )
        await crud.delete_payout_progress(db, progress_key)
        await db.commit()
        return {
            "ok": True,
            "status": WithdrawalStatus.PENDING,
            "reserved": False,
            "safe_to_send": False,
            "evidence_only": True,
            "wallet_rejection_recorded": wallet_refusal,
            "client_not_dispatched_recorded": not wallet_refusal,
            "query_id": req.query_id,
            "request_id": withdrawal_id,
            "payout_ref": None,
            "tx_hash": None,
        }

    @staticmethod
    async def record_payout_evidence(
        db: AsyncSession,
        *,
        withdrawal_id: int,
        req: WithdrawalApproveRequest,
        admin: AdminUser,
    ) -> dict[str, Any]:
        (
            'Bind the authenticated wallet response and settle the '
            'authorized payout atomically.'
        )
        RBAC.require_role(admin, AdminRole.MODERATOR)
        row = (
            await crud.lock_payout_evidence(db, {"wid": withdrawal_id})
        ).fetchone()
        if not row:
            raise ValueError("Заявка на вывод не найдена")
        if row.status == WithdrawalStatus.PAID:
            return {
                "ok": True,
                "status": WithdrawalStatus.PAID,
                "payout_ref": row.payout_ref,
                "tx_hash": row.tx_hash,
                "evidence_only": True,
                "safe_to_send": False,
            }
        if row.status != WithdrawalStatus.PENDING:
            raise EfhcConflictError("withdrawal is not pending")
        ref = str(row.payout_ref or "")
        reserved = _parse_payout_reservation_ref(ref)
        if (
            reserved is None
            or reserved.sender_wallet_address is None
            or reserved.admin_global_id != admin.global_id
            or reserved.withdrawal_id != withdrawal_id
            or str(row.processing_idempotency_key or "")
            != req.idempotency_key
            or str(req.payout_ref or "").strip() != ref
        ):
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_RESERVATION_REQUIRED"
            )
        binding = await _resolve_reserved_sender(
            db, admin=admin, reservation=reserved
        )
        _assert_claimed_sender_matches_binding(
            req.sender_wallet_address,
            binding_address=binding.wallet_address,
        )
        if req.tx_hash:
            raise EfhcConflictError(
                "WITHDRAWAL_SCHEDULER_CONFIRMATION_ONLY"
            )
        if not req.external_message_boc:
            if not reserved.external_message_hash:
                raise EfhcConflictError(
                    "WITHDRAWAL_EXTERNAL_MESSAGE_REQUIRED"
                )
            return {
                "ok": True,
                "status": WithdrawalStatus.PENDING,
                "payout_ref": ref,
                "external_message_hash": reserved.external_message_hash,
                "tx_hash": row.tx_hash,
                "evidence_only": True,
                "safe_to_send": False,
            }
        if not req.wallet_send_confirmed:
            raise ValueError("WITHDRAWAL_WALLET_EVIDENCE_REQUIRED")
        if (
            not RBAC.is_superadmin(admin)
            or not row.hold_done
            or row.refund_done
        ):
            raise EfhcConflictError(
                "WITHDRAWAL_PAYOUT_ORIGINAL_AUTHORITY_REQUIRED"
            )
        message_hash = external_message_commitment(
            req.external_message_boc, sender=binding.wallet_address
        )
        if reserved.external_message_hash is not None:
            if message_hash != reserved.external_message_hash:
                raise EfhcConflictError(
                    "WITHDRAWAL_EXTERNAL_MESSAGE_MISMATCH"
                )
        else:
            updated_ref = _message_reservation_ref(
                reserved, message_hash
            )
            if len(updated_ref) > 128:
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_REFERENCE_TOO_LONG"
                )
            await crud.lock_payout_hash(
                db, {"tx_hash": f"payout-message:{message_hash}"}
            )
            duplicate = (
                await crud.read_conflicting_payout_external_message(
                    db,
                    {
                        "wid": withdrawal_id,
                        "suffix": (
                            ':'
                            f"""{
                                _payout_b64(bytes.fromhex(message_hash))
                            }"""
                        ),
                    },
                )
            ).scalar_one_or_none()
            if duplicate is not None:
                raise EfhcConflictError(
                    "WITHDRAWAL_EXTERNAL_MESSAGE_ALREADY_USED"
                )
            updated = await crud.bind_payout_external_message(
                db,
                {
                    "wid": withdrawal_id,
                    "previous_ref": ref,
                    "updated_ref": updated_ref,
                    "ik": req.idempotency_key,
                },
            )
            if int(getattr(updated, "rowcount", 0) or 0) != 1:
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_RESERVATION_RACE"
                )
            await AdminLogger.write(
                db,
                actor_global_id=admin.global_id,
                admin_id=admin.id,
                action="WITHDRAWAL_EXTERNAL_MESSAGE_RECORDED",
                entity="withdrawal",
                entity_id=withdrawal_id,
                details=f"external_message_hash={message_hash}",
                required=True,
            )
            ref = updated_ref
        if str(row.payout_ref).startswith(
            f"{_PAYOUT_RESERVATION_PREFIX}:"
        ):
            nonce = int(str(row.payout_ref).rsplit(":", 1)[-1], 16)
            await crud.delete_payout_progress(
                db, f"payout.chain.progress.{withdrawal_id}.{nonce}"
            )
        result = await WithdrawalsService._finalize_network_payout(
            db,
            withdrawal_id=withdrawal_id,
            req=WithdrawalApproveRequest(
                idempotency_key=req.idempotency_key,
                payout_ref=ref,
                wallet_send_confirmed=True,
                wallet_provider=req.wallet_provider,
                sender_wallet_address=binding.wallet_address,
                confirmation_mode="wallet_send",
            ),
            admin=_OriginalPayoutActor(
                admin.id, admin.global_id, AdminRole.SUPERADMIN
            ),
            authority=_TONCONNECT_SETTLEMENT_AUTHORITY,
        )
        return {
            **result,
            "external_message_hash": message_hash,
            "evidence_only": True,
            "safe_to_send": False,
        }

    @staticmethod
    async def approve_withdrawal(
        db: AsyncSession,
        *,
        withdrawal_id: int,
        req: WithdrawalApproveRequest,
        admin: AdminUser,
    ) -> dict[str, Any]:
        (
            'Retired internal compatibility path; only network '
            'reconciliation settles.'
        )
        raise EfhcConflictError(
            "WITHDRAWAL_SCHEDULER_CONFIRMATION_ONLY"
        )

    @staticmethod
    async def mark_withdrawal_paid(
        db: AsyncSession,
        *,
        withdrawal_id: int,
        req: WithdrawalApproveRequest,
        admin: AdminUser,
    ) -> dict[str, Any]:
        (
            'Retired internal compatibility path; only network '
            'reconciliation settles.'
        )
        raise EfhcConflictError(
            "WITHDRAWAL_SCHEDULER_CONFIRMATION_ONLY"
        )

    @staticmethod
    async def reject_withdrawal(
        db: AsyncSession,
        *,
        withdrawal_id: int,
        reason: str,
        idempotency_key: str,
        admin: AdminUser,
        comment_override: str | None = None,
        comment_auto_translated: bool = False,
    ) -> dict[str, Any]:
        """Отклоняет заявку на вывод EFHC с идемпотентностью."""
        RBAC.require_role(admin, AdminRole.MODERATOR)
        ik = str(idempotency_key).strip()
        if not ik:
            raise ValueError("idempotency_key обязателен")

        r_req: Result = await crud.lock_rejected_withdrawal(
            db, {"wid": withdrawal_id}
        )
        row = r_req.fetchone()
        if not row:
            raise ValueError("Заявка на вывод не найдена")

        final_statuses = (
            WithdrawalStatus.PAID,
            WithdrawalStatus.REJECTED,
            WithdrawalStatus.CANCELED,
        )
        processing_ik = str(row.processing_idempotency_key or "")
        if row.status in final_statuses:
            if (
                row.status == WithdrawalStatus.REJECTED
                and processing_ik == ik
            ):
                return {
                    "ok": True,
                    "status": WithdrawalStatus.REJECTED,
                    "reason": reason,
                    "idempotency_key": ik,
                }
            raise EfhcConflictError("already processed")
        if processing_ik:
            payout_ref_row = (
                await crud.read_payout_ref(
                    db, {"wid": withdrawal_id}, SCHEMA_CORE=SCHEMA_CORE
                )
            ).scalar_one_or_none()
            if (
                _parse_payout_reservation_ref(payout_ref_row)
                is not None
            ):
                raise EfhcConflictError(
                    "WITHDRAWAL_PAYOUT_RESERVED_REJECT_FORBIDDEN"
                )
            if processing_ik == ik:
                return {
                    "ok": True,
                    "status": str(row.status),
                    "reason": reason,
                    "idempotency_key": ik,
                }
            raise EfhcConflictError(
                "withdrawal already processing with another key"
            )

        r_rej: Result = await crud.mark_rejected(
            db,
            {
                "ik": ik,
                "reason": reason[:500],
                "wid": withdrawal_id,
            },
        )
        row = r_rej.fetchone()
        if not row:
            await AdminLogger.write(
                db,
                actor_global_id=admin.global_id,
                admin_id=admin.id,
                action="WITHDRAWAL_REJECT_FORBIDDEN",
                entity="withdrawal",
                entity_id=withdrawal_id,
                details="transition forbidden",
            )
            raise ValueError("Переход запрещён")

        if bool(row.hold_done) and not bool(row.refund_done):
            await credit_user_from_bank_nocommit(
                db,
                global_id=int(row.global_id),
                amount=d8(row.amount),
                reason="withdraw_refund",
                idempotency_key=f"{str(row.idempotency_key)}:refund",
            )
            refund_marker = await crud.mark_refunded(
                db, {"wid": withdrawal_id}
            )
            if int(getattr(refund_marker, "rowcount", 0) or 0) == 0:
                raise RuntimeError("withdraw refund marker race")

        await AdminLogger.write(
            db,
            actor_global_id=admin.global_id,
            admin_id=admin.id,
            action="WITHDRAWAL_REJECT",
            entity="withdrawal",
            entity_id=withdrawal_id,
            details=reason,
            required=True,
        )
        outcome_bundle = await build_withdraw_outcome_bundle(
            db,
            request_id=withdrawal_id,
            tg_id=int(row.tg_id) if row.tg_id is not None else None,
            global_id=int(row.global_id),
            outcome_kind="reject",
            manual_comment=(comment_override or reason),
            auto_translated=bool(comment_auto_translated),
        )
        outcome_bundle.metadata.update(
            {
                "status": WithdrawalStatus.REJECTED,
                "reason": reason,
                "telegram_delivery": "pending",
            }
        )
        await save_withdraw_outcome_event(
            db,
            bundle=outcome_bundle,
        )
        message = f"Отклонён вывод #{withdrawal_id}: {reason}"
        notification_id = await AdminNotifier.notify_generic(
            db,
            event="WITHDRAWAL_REJECT",
            message=message,
            send_telegram=False,
        )
        await db.commit()
        await _deliver_withdraw_notifications_after_commit(
            db,
            bundle=outcome_bundle,
            notification_id=notification_id,
            event="WITHDRAWAL_REJECT",
            message=message,
        )
        return {
            "ok": True,
            "status": WithdrawalStatus.REJECTED,
            "reason": reason,
            "idempotency_key": ik,
            "outcome": {
                "request_id": outcome_bundle.request_id,
                "global_id": f"{int(outcome_bundle.global_id):010d}",
                "outcome_kind": outcome_bundle.outcome_kind,
                "locale": outcome_bundle.locale,
                "comment": {
                    "text": outcome_bundle.comment.text,
                    "template_key": outcome_bundle.comment.template_key,
                    "source": outcome_bundle.comment.source,
                    "locale": outcome_bundle.comment.locale,
                    "manual_override_used": (
                        outcome_bundle.comment.manual_override_used
                    ),
                    "auto_translated": (
                        outcome_bundle.comment.auto_translated
                    ),
                },
                "promo": None,
                "top_zone_enabled": False,
                "metadata": outcome_bundle.metadata,
            },
        }

    # --------------------------------------------------------------
    # БЛОК 3. Бонусные выплаты EFHC (bonus_awards → бонусный баланс)
    # --------------------------------------------------------------

    @staticmethod
    async def list_bonus_awards(
        db: AsyncSession,
        filters: BonusAwardFilters,
    ) -> list[BonusAwardRecord]:
        """
        Возвращает legacy bonus_awards, если таблица есть.

        В активном каноне таблицы нет: возвращается пустой список.
        Фильтрация выполняется по resolved global_id, status, source
        и vip_only.
        """
        if not await _legacy_bonus_awards_table_exists(db):
            return []

        where = ["1=1"]
        params: dict[str, Any] = {
            "limit": filters.limit,
            "offset": filters.offset,
        }
        if filters.global_id is not None:
            where.append("u.global_id = :global_id")
            params["global_id"] = int(filters.global_id)
        if filters.status is not None:
            where.append("b.status = :st")
            params["st"] = filters.status
        if filters.source is not None:
            where.append("b.source = :src")
            params["src"] = filters.source
        if filters.vip_only:
            where.append("u.is_vip = TRUE")

        order = "DESC" if filters.sort_desc else "ASC"
        where_clause = " AND ".join(where)
        r: Result = await crud.read_legacy_bonus_awards(
            db,
            params,
            SCHEMA_ADMIN=SCHEMA_ADMIN,
            SCHEMA_CORE=SCHEMA_CORE,
            where_clause=where_clause,
            order=order,
        )
        out: list[BonusAwardRecord] = []
        for row in r.fetchall():
            created = row.created_at
            processed = getattr(row, "processed_at", None)
            created_iso = getattr(created, "isoformat", None)
            created_s = (
                created_iso() if callable(created_iso) else str(created)
            )
            iso = getattr(processed, "isoformat", None)
            processed_s = iso() if callable(iso) else None
            meta_raw = getattr(row, "meta_json", None)
            meta_json = str(meta_raw) if meta_raw is not None else None
            out.append(
                BonusAwardRecord(
                    id=int(row.id),
                    global_id=f"{int(row.global_id):010d}",
                    amount_efhc=str(row.amount),
                    status=str(row.status),
                    source=str(row.source),
                    created_at=created_s,
                    processed_at=processed_s,
                    meta_json=meta_json,
                    is_vip=bool(row.is_vip),
                )
            )
        return out

    @staticmethod
    async def process_bonus_award(
        db: AsyncSession,
        *,
        award_id: int,
        req: BonusAwardProcessRequest,
        admin: AdminUser,
    ) -> dict[str, Any]:
        """
        Выплачивает бонус EFHC по записи bonus_awards.

          • Требует статус PENDING или ERROR.
          • Использует credit_user_bonus_from_bank(...).
          • Обновляет статус bonus_awards на PAID и сохраняет ключ.
          • Идемпотентен по полю processing_idempotency_key.

        RBAC:
          • Минимум MODERATOR.
        """
        RBAC.require_role(admin, AdminRole.MODERATOR)
        await _ensure_legacy_bonus_awards_table(db)
        if not req.idempotency_key.strip():
            raise ValueError("idempotency_key обязателен")

        # Читаем запись
        r: Result = await crud.lock_legacy_bonus_award(
            db, {"aid": award_id}
        )
        row = r.fetchone()
        if not row:
            raise ValueError("Бонусная запись не найдена")

        final_statuses = (
            BonusAwardStatus.PAID,
            BonusAwardStatus.REJECTED,
        )
        if row.status in final_statuses:
            return {
                "ok": False,
                "status": str(row.status),
                "detail": "Бонус уже обработан",
            }

        # Идемпотентность
        if row.processing_idempotency_key:
            processing_ik = str(row.processing_idempotency_key)
            if processing_ik == req.idempotency_key:
                logger.info(
                    "process_bonus_award: idem=%s aid=%s",
                    req.idempotency_key,
                    award_id,
                )
                return {
                    "ok": True,
                    "status": str(row.status),
                    "idempotency_key": req.idempotency_key,
                }
            else:
                raise ValueError(
                    "Бонус уже обрабатывается с другим ключом"
                )

        tg_id = int(row.tg_id)
        amount = d8(row.amount)
        src = str(row.source)

        meta = {
            "admin_id": admin.id,
            "admin_role": admin.role,
            "award_id": award_id,
            "source": src,
        }

        owner_global_id = int(row.global_id)
        try:
            await credit_user_bonus_from_bank(
                db,
                global_id=owner_global_id,
                amount=amount,
                reason=f"bonus_award:{src}",
                idempotency_key=req.idempotency_key,
                meta=meta,
            )
        except Exception as e:
            err_text = f"{type(e).__name__}: {e}"
            logger.warning(
                "process_bonus_award: credit failed aid=%s tg=%s: %s",
                award_id,
                tg_id,
                err_text,
            )
            res = await crud.write_legacy_bonus_error(
                db, {"ik": req.idempotency_key, "aid": award_id}
            )
            if getattr(res, "rowcount", 0) == 0:
                logger.warning(
                    (
                        "BONUS_AWARD ERROR update skipped "
                        "(not PENDING): aid=%s"
                    ),
                    award_id,
                )
            await AdminLogger.write(
                db,
                actor_global_id=admin.global_id,
                admin_id=admin.id,
                action="BONUS_AWARD_ERROR",
                entity="bonus_awards",
                entity_id=award_id,
                details=err_text,
            )
            msg = f"Не удалось начислить бонус EFHC: {err_text}"
            raise ValueError(msg) from e

        res = await crud.mark_legacy_bonus_paid(
            db, {"ik": req.idempotency_key, "aid": award_id}
        )
        if getattr(res, "rowcount", 0) == 0:
            logger.warning(
                (
                    "BONUS_AWARD PAID update skipped "
                    "(not PENDING): aid=%s"
                ),
                award_id,
            )

        amount_s = format_decimal_str(amount, EFHC_DECIMALS)
        details = (
            f"global_id={int(row.global_id):010d}; "
            f"telegram_delivery_recipient={tg_id}; amount={amount_s}"
        )
        await AdminLogger.write(
            db,
            actor_global_id=admin.global_id,
            admin_id=admin.id,
            action="BONUS_AWARD_PAID",
            entity="bonus_awards",
            entity_id=award_id,
            details=details,
        )

        message = (
            f"Выплачен бонус {amount_s} EFHC аккаунту "
            f"{int(row.global_id):010d} (bonus)"
        )
        payload = {
            "award_id": award_id,
            "global_id": f"{int(row.global_id):010d}",
            "amount": amount_s,
            "source": src,
            "admin_id": admin.id,
        }
        outcome_bundle = await build_withdraw_outcome_bundle(
            db,
            request_id=award_id,
            tg_id=tg_id,
            global_id=int(row.global_id),
            outcome_kind="success",
            manual_comment=req.comment_override,
            auto_translated=bool(req.comment_auto_translated),
        )
        outcome_bundle.metadata.update(
            {
                "status": WithdrawalStatus.PAID,
                "tx_hash": req.tx_hash or "",
                "payout_ref": req.payout_ref or "",
                "wallet_send_confirmed": bool(
                    req.wallet_send_confirmed
                ),
                "wallet_provider": req.wallet_provider or "",
                "sender_wallet_address": (
                    req.sender_wallet_address or ""
                ),
            }
        )
        await save_withdraw_outcome_event(
            db,
            bundle=outcome_bundle,
        )
        payload_json = json.dumps(payload, ensure_ascii=False)
        await AdminNotifier.notify_generic(
            db,
            event="BONUS_AWARD_PAID",
            message=message,
            payload_json=payload_json,
        )

        return {
            "ok": True,
            "status": BonusAwardStatus.PAID,
            "idempotency_key": req.idempotency_key,
        }

    @staticmethod
    async def reject_bonus_award(
        db: AsyncSession,
        *,
        award_id: int,
        reason: str,
        admin: AdminUser,
    ) -> dict[str, Any]:
        """
        Отклоняет бонусную выплату (без движения средств).

        Используется, если запись bonus_awards создана ошибочно или
        больше не актуальна.
        """
        RBAC.require_role(admin, AdminRole.MODERATOR)
        await _ensure_legacy_bonus_awards_table(db)

        r: Result = await crud.lock_legacy_bonus_rejection(
            db, {"aid": award_id}
        )
        row = r.fetchone()
        if not row:
            raise ValueError("Бонусная запись не найдена")

        final_statuses = (
            BonusAwardStatus.PAID,
            BonusAwardStatus.REJECTED,
        )
        if row.status in final_statuses:
            return {
                "ok": False,
                "status": str(row.status),
                "detail": "Бонус уже обработан",
            }

        res = await crud.mark_legacy_bonus_rejected(
            db, {"aid": award_id}
        )
        if getattr(res, "rowcount", 0) == 0:
            logger.warning(
                (
                    "BONUS_AWARD REJECTED update skipped "
                    "(not PENDING): aid=%s"
                ),
                award_id,
            )

        await AdminLogger.write(
            db,
            actor_global_id=admin.global_id,
            admin_id=admin.id,
            action="BONUS_AWARD_REJECT",
            entity="bonus_awards",
            entity_id=award_id,
            details=reason,
        )

        await AdminNotifier.notify_generic(
            db,
            event="BONUS_AWARD_REJECT",
            message=f"Отклонён бонус  # {award_id}: {reason}",
        )

        return {"ok": True, "status": BonusAwardStatus.REJECTED}


_DISPATCH_KEY = "payout.chain.dispatch"
_LOCK = hashlib.sha256(_DISPATCH_KEY.encode("ascii")).digest()
_LOCK_KEYS = (
    int.from_bytes(_LOCK[:4], "big", signed=True),
    int.from_bytes(_LOCK[4:8], "big", signed=True),
)


async def _eligible_payout_claims(
    db: AsyncSession, after: int, limit: int,
) -> list[Any]:
    return list((
        await crud.list_pending_payout_claims(
            db, {"after_id": after, "limit": limit},
            SCHEMA_CORE=SCHEMA_CORE, SCHEMA_ADMIN=SCHEMA_ADMIN,
        )
    ).fetchall())


async def enqueue_pending_payouts(db: AsyncSession) -> int:
    """Persist unresolved withdrawal IDs; no provider reads."""
    from app.crud.ton_verification_jobs_crud import enqueue

    raw = (
        await progress_crud.read_ton_provider_progress(
            db, _DISPATCH_KEY
        )
    ).scalar_one_or_none()
    after = int(raw or "0")
    if after < 0:
        raise ValueError("invalid payout dispatch cursor")
    rows = await _eligible_payout_claims(db, after, 1000)
    if not rows and after:
        rows = await _eligible_payout_claims(db, 0, 1000)
    inserted = 0
    for row in rows:
        withdrawal_id = int(row.id)
        reservation = _parse_payout_reservation_ref(str(row.payout_ref))
        if (
            reservation is None
            or reservation.withdrawal_id != withdrawal_id
        ):
            continue
        required: Provider | None = (
            None
            if reservation.external_message_hash or row.has_tx_hash
            else "toncenter"
        )
        inserted += int(await enqueue(
            db,
            kind="payout_verification",
            reference=str(withdrawal_id),
            required_provider=required,
        ))
    if rows and not await (
        progress_crud.compare_set_ton_provider_progress(
            db, _DISPATCH_KEY, raw, str(int(rows[-1].id))
        )
    ):
        await db.rollback()
        return 0
    await db.commit()
    return inserted


async def verify_queued_payout(
    withdrawal_id: int, provider: Provider,
) -> bool:
    """A lease is a read opportunity, never payout authorization."""
    if type(withdrawal_id) is not int or withdrawal_id <= 0:
        raise ValueError("invalid queued withdrawal ID")
    if provider not in ("tonapi", "toncenter"):
        raise ValueError("invalid queued payout provider")
    async with db_session() as db:
        row = (
            await crud.read_payout_reservation(
                db, {"wid": withdrawal_id}, SCHEMA_CORE=SCHEMA_CORE
            )
        ).fetchone()
        if row is None or row.status in {
            WithdrawalStatus.PAID, WithdrawalStatus.REJECTED,
            WithdrawalStatus.CANCELED,
        }:
            return True
        if row.status != WithdrawalStatus.PENDING:
            return False
        # Preserve existing expiry/cancellation eligibility and avoid
        # provider reads for a released reservation.
        eligible = await _eligible_payout_claims(
            db, withdrawal_id - 1, 1,
        )
        if not eligible or int(eligible[0].id) != withdrawal_id:
            return False
        parsed = _parse_payout_reservation_ref(
            str(eligible[0].payout_ref)
        )
        if parsed is None or parsed.withdrawal_id != withdrawal_id:
            return False
        if (provider == "tonapi" and not parsed.external_message_hash
                and not eligible[0].has_tx_hash):
            return False
        budget = PayoutReadBudget(monotonic()).for_claim(60.0)
        try:
            result = await asyncio.wait_for(
                WithdrawalsService.reconcile_payout(
                    db, withdrawal_id=withdrawal_id, budget=budget,
                    provider_only=provider,
                ),
                timeout=60.0,
            )
        finally:
            await db.rollback()
        # Still-pending requests may be re-reserved under the same ID.
        return result.get("status") in {
            WithdrawalStatus.PAID, WithdrawalStatus.REJECTED,
            WithdrawalStatus.CANCELED,
        }


async def run_network_reconciliation_once() -> dict[str, int]:
    """Enqueue unresolved claims and review cancellations, DB only."""
    async with db_session() as guard:
        if not (
            await progress_crud.try_ton_advisory_lock(
                guard, *_LOCK_KEYS
            )
        ).scalar_one():
            return {"checked": 0, "settled": 0, "enqueued": 0}
        async with db_session() as db:
            enqueued = await enqueue_pending_payouts(db)
            from app.services.withdraw_service import (
                finalize_ready_cancellations,
                read_pending_payout_cancel_review,
            )

            await finalize_ready_cancellations(db)
            # Independent bounded consistency check: even a legacy claim
            # excluded
            # from settlement must be visible to OWNER, without repeated
            # alerts.
            (
                review_count,
                review_ids,
            ) = await read_pending_payout_cancel_review(db)
            review_key = "withdrawal.cancel.review.summary"
            review_payload = json.dumps(
                {"count": review_count, "request_ids": review_ids},
                sort_keys=True,
            )
            previous_review = (
                await progress_crud.read_ton_provider_progress(
                    db, review_key
                )
            ).scalar_one_or_none()
            if review_payload != previous_review:
                notice = None
                if await (
                    progress_crud
                    .compare_set_ton_provider_progress
                )(
                    db, review_key, previous_review, review_payload
                ):
                    if review_count:
                        review_message = (
                            'Требуется проверка резервов вывода: '
                            f"""{review_count}"""
                            '. Заявки: '
                            f"""{', '.join(map(str, review_ids))}"""
                        )
                        notice = await AdminNotifier.notify_generic(
                            db,
                            event="withdrawals.cancel_review",
                            message=review_message,
                            payload_json=review_payload,
                            send_telegram=False,
                        )
                    await db.commit()
                    if notice is not None:
                        await AdminNotifier.send_telegram_after_commit(
                            notification_id=notice,
                            event="withdrawals.cancel_review",
                            message=review_message,
                        )
                else:
                    await db.rollback()
            else:
                await db.rollback()
            return {"checked": 0, "settled": 0, "enqueued": enqueued}


__all__ = [
    "WithdrawalStatus",
    "BonusAwardStatus",
    "WithdrawalFilters",
    "BonusAwardFilters",
    "WithdrawalRecord",
    "BonusAwardRecord",
    "WithdrawalApproveRequest",
    "BonusAwardProcessRequest",
    "WithdrawalsService",
    "LEGACY_BONUS_AWARDS_NO_ACTIVE_TABLE",
]
