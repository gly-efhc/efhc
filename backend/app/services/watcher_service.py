# backend/app/services/watcher_service.py
# =====================================================================
# EFHC Bot — Вотчер входящих платежей TON (автозачисления через Банк)
# --------------------------------------------------------------------
# Назначение:
# Обрабатывает входящие транзакции TON по адресу проекта, разбирает MEMO
# по канону и выполняет действия: PaymentIntent settlement EFHC-пакетов,
# создание заявки на NFT (ручная выдача), автоматический депозит EFHC по
# правилам. Все денежные движения — строго через банковский сервис.
#
# Канон/инварианты:
# • Только посекундная генерация в проекте (здесь не применяется).
# • Денежные операции производит единый банк: никакой «эмиссии в обход».
# • P2P запрещён. Обратной конверсии EFHC→kWh нет.
# • NFT: только заявка (PAID_PENDING_MANUAL), никакой автодоставки.
# • Идемпотентность по tx_hash (UNIQUE в ton_inbox_logs) + read-through.
# • Идентификация пользователя:
# 1) по active + verified wallet binding в wallet_bindings,
# 2) при legacy Telegram MEMO — через provider resolution до global_id.
#
# ИИ-защиты / самовосстановление:
# • Read-through: повторная обработка одной транзакции не даёт дублей
# (UNIQUE(tx_hash) + возврат финального результата).
# • «Догон хвостов»: повторная обработка логов
#   с не финальными статусами.
# у которых next_retry_at IS NULL или <= NOW().
# • Деградация: сетевые/временные ошибки TON API не рушат цикл —
# помечаются error_* и переигрываются отдельно.
#
# Запреты:
# • Этот модуль не создаёт NFT и не меняет ставки генерации.
# • Не трогает пользовательские балансы напрямую — только через Банк
# (app.services.transactions_service).
# =====================================================================

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any, cast

from app.contracts.ton_watcher_contract import IncomingTx, TonAPIEvent
from app.core.config_core import get_settings
from app.core.ton_provider_credentials import resolve_ton_provider_key
from app.core.logging_core import get_logger
from app.crud import watcher_crud as crud
from app.deps import d8
from app.domain.finance.efhc_amounts import efhc_from_jetton_atomic
from app.domain.finance.external_amounts import (
    external_amount_from_atomic,
    external_amount_from_display,
)
from app.identity.types import (
    global_id_from_database,
    global_id_to_database,
    parse_global_id,
)
from app.integrations.ton_memo import (
    DEPOSIT_OWNER_CONFLICT_NOTE,
    DepositOwnerConflict,
    parse_memo_for_watcher,
    resolve_canonical_deposit_owner,
)
from app.integrations.ton_sdk_incoming import lookup_exact_sdk_incoming
from app.lib.time import utcnow
from app.lib.ton_address import (
    TonAddressError,
    canonicalize_ton_address,
)
from app.services.financial_execution_window import (
    CODE_EXECUTION_EXPIRED,
    CODE_FIRST_SEEN_EXPIRED,
    trusted_datetime_from_unix,
    validate_external_financial_execution,
)
from app.services.intent_payload_parsing_service import (
    parse_intent_payload,
)
from app.services.jetton_parsing_service import (
    parse_jetton_payload_envelope,
    parse_payment_intent_transport_from_tx,
)
from app.services.payment_reconciliation_service import (
    ConfirmPaymentResult,
    confirm_payment_intent,
)
from app.services.shop_payment_tx_hash_lock_service import (
    claim_tx_hash_settlement,
)
from app.services.shop_service import (
    ITEM_TYPE_EFHC_PACKAGE,
    ITEM_TYPE_NFT_VIP,
)
from app.services.transactions_service import (
    credit_user_from_bank_nocommit,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
settings = get_settings()
SCHEMA = getattr(settings, "DB_SCHEMA_CORE", "efhc_core")


def _global_id_db(global_id: str) -> int:
    """Явная DB-граница для канонического десятизначного global_id."""
    return cast(int, global_id_to_database(parse_global_id(global_id)))


TON_MAIN_WALLET: str = str(settings.TON_MAIN_WALLET or "")
if not TON_MAIN_WALLET:
    logger.warning(
        "[WATCHER] TON_MAIN_WALLET is not set in config "
        "— watcher will not work correctly."
    )

# --------------------------------------------------------------------
# Разбор MEMO канонически принадлежит app.integrations.ton_memo.
# --------------------------------------------------------------------


def _parse_memo(memo: str) -> tuple[str, dict[str, int | str]]:
    """Разобрать MEMO через общий TON memo SSOT adapter."""
    parsed = parse_memo_for_watcher(memo)
    return cast(tuple[str, dict[str, int | str]], parsed)


# --------------------------------------------------------------------
# Статусы ton_inbox_logs.
# --------------------------------------------------------------------
STATUS_RECEIVED = "received"
STATUS_PARSED = "parsed"
STATUS_CREDITED = "credited"
STATUS_PAID_AUTO = "paid_auto"
STATUS_NFT_MANUAL = "paid_pending_manual"
STATUS_ERROR_MEMO = "error_bad_memo"
STATUS_ERROR_USER = "error_user_not_found"
STATUS_ERROR_NET = "error_network_retry"
STATUS_ERROR_SYS = "error_retry"
STATUS_PENDING_MAP = "parsed_pending_mapping"
STATUS_PENDING_MANUAL = "pending_manual"
STATUS_EXPIRED_NO_CREDIT = "expired_no_credit"

# Маркер read-through защиты: WHERE external_tx_hash = :h
# Маркер read-through защиты: external_tx_hash = :h
# Маркер fail-closed защиты: shop_external confirm blocked
# Маркер fail-closed защиты: pending order not found
# Маркер fail-closed защиты: if not o:

FINAL_STATUSES = {
    STATUS_CREDITED,
    STATUS_PAID_AUTO,
    STATUS_NFT_MANUAL,
    STATUS_PENDING_MANUAL,
    STATUS_EXPIRED_NO_CREDIT,
}


def watcher_retry_error(*results: dict[str, int]) -> str | None:
    """Classify outcomes that prevent a Watcher pass from succeeding."""
    if any(
        stats.get("error_network") or stats.get(STATUS_ERROR_NET)
        for stats in results
    ):
        return "TON_UPSTREAM_UNAVAILABLE"
    if any(stats.get(STATUS_ERROR_SYS) for stats in results):
        return "TON_SETTLEMENT_RETRY_PENDING"
    return None


# IncomingTx is imported from the neutral watcher contract.


def _now_utc() -> datetime:
    """Вернуть текущее UTC-время как timezone-aware datetime."""
    return cast(datetime, utcnow())


def _retry_backoff_delay(retries_count: int) -> timedelta:
    """Вернуть ограниченную экспоненциальную задержку повтора."""
    n = max(1, int(retries_count))
    base_sec = 30
    cap_sec = 15 * 60
    # Once the cap is reached, never construct an unbounded integer.
    sec = min(cap_sec, base_sec * (2 ** min(n - 1, 5)))
    return timedelta(seconds=int(sec))


async def _get_inbox_retries_count(
    db: AsyncSession,
    *,
    tx_hash: str,
) -> int:
    """Вернуть текущий счётчик повторов из ton_inbox_logs."""
    r = await crud.read_inbox_retry_count(db, {"tx_hash": str(tx_hash)})
    v = r.scalar()
    try:
        return int(v or 0)
    except Exception:
        return 0


def _norm_addr(addr: str) -> str:
    (
        'Нормализовать корректный TON-адрес в canonical storage format '
        'EFHC.'
    )
    cleaned = (addr or "").replace(" ", "")
    if not cleaned:
        return ""
    try:
        return cast(str, canonicalize_ton_address(cleaned))
    except TonAddressError:
        return cleaned


async def _record_unmatched_incoming(
    db: AsyncSession,
    *,
    tx_hash: str,
    asset: str,
    amount_asset: Decimal,
    from_address: str,
    to_address: str,
    memo: str,
    utime: int,
    reason: str,
) -> None:
    """Зафиксировать входящую транзакцию без каноничного payload.

    Правило SSOT:
    • Автоначисление возможно:
      - по payload/intent (канон EFHC:purpose:id:global_id),
      - либо при пустом MEMO по привязанному кошельку,
        с обязательной записью в unmatched_incoming.
    """

    asset_u = str(asset or "TON").upper()
    exact_meta: dict[str, Any] = {}
    if asset_u in {"TON", "USDT"}:
        external = external_amount_from_display(
            asset_u, amount_asset, require_positive=False
        )
        compatibility_amount = external.display.quantize(
            Decimal("0.00000001"), rounding=ROUND_DOWN
        )
        exact_meta = {
            "external_amount_atomic": str(external.atomic),
            "external_decimals": int(external.decimals),
            "external_amount_display": external.display_text,
            "amount_asset_d8_role": "frozen_schema_compatibility_only",
        }
    else:
        compatibility_amount = d8(amount_asset)
    await crud.insert_unmatched_incoming(
        db,
        {
            "tx": str(tx_hash),
            "asset": asset_u,
            "amt": compatibility_amount,
            "fa": str(from_address or ""),
            "ta": str(to_address or ""),
            "memo": str(memo or ""),
            "ut": int(utime or 0),
            "reason": str(reason or "unmatched"),
            "meta": json.dumps(exact_meta, ensure_ascii=False),
            "now": _now_utc(),
        },
    )


async def _confirm_payment_intent(
    db: AsyncSession,
    *,
    intent_id: int,
    global_id: str,
    provider_tg_id: int | None,
    purpose: str,
    payload: str,
    tx_hash: str,
    amount_asset: Decimal | None,
    asset: str,
    external_amount_atomic: int | str | None = None,
    external_decimals: int | None = None,
    to_address: str,
    observed_payer_wallet: str | None = None,
    trusted_operation_at: datetime | None = None,
    server_first_seen_at: datetime | None = None,
    return_note: bool = False,
    credit_user_from_bank_fn: Callable[..., Any] | None = None,
) -> str | ConfirmPaymentResult:
    (
        'Внутренний compatibility/dependency seam над canonical '
        'reconciliation.\n\n    Новая бизнес-логика не должна '
        'подтверждать платежи здесь напрямую:\n    единственная '
        'canonical точка — ``confirm_payment_intent`` из\n    '
        '``payment_reconciliation_service``. Обёртка сохраняется для '
        'watcher\n    orchestration и контролируемой dependency '
        'injection.\n    '
    )
    result = await confirm_payment_intent(
        db,
        intent_id=intent_id,
        global_id=global_id,
        provider_tg_id=provider_tg_id,
        purpose=purpose,
        payload=payload,
        tx_hash=tx_hash,
        amount_asset=amount_asset,
        asset=asset,
        external_amount_atomic=external_amount_atomic,
        external_decimals=external_decimals,
        to_address=to_address,
        observed_payer_wallet=observed_payer_wallet,
        trusted_operation_at=trusted_operation_at,
        server_first_seen_at=server_first_seen_at,
        status_credited=STATUS_CREDITED,
        status_paid_auto=STATUS_PAID_AUTO,
        status_error_memo=STATUS_ERROR_MEMO,
        status_error_sys=STATUS_ERROR_SYS,
        status_pending_manual=STATUS_PENDING_MANUAL,
        item_type_efhc_package=ITEM_TYPE_EFHC_PACKAGE,
        item_type_nft_vip=ITEM_TYPE_NFT_VIP,
        now_func=_now_utc,
        logger_obj=logger,
        credit_user_from_bank_fn=credit_user_from_bank_fn,
    )
    if return_note:
        return result
    return str(result.status)


def _transport_meta_for_tx(
    tx: IncomingTx | TonAPIEvent,
) -> dict[str, Any]:
    (
        'Сохранить exact transport evidence для безопасного retry без '
        'DDL.'
    )
    parsed = parse_payment_intent_transport_from_tx(tx=tx)
    decision = parsed.decision
    raw_asset = str(getattr(tx, "asset", "TON") or "TON").upper()
    financial_asset = {
        "EFHCJ": "EFHC",
        "JETTON_UNKNOWN": "UNKNOWN",
    }.get(decision.confirm_asset, decision.confirm_asset)
    native_atomic = 0
    try:
        native_atomic = int(
            (
                Decimal(str(getattr(tx, "amount", 0) or 0))
                * Decimal("1000000000")
            ).to_integral_value()
        )
    except Exception:
        native_atomic = 0
    return {
        "transport_version": 2,
        "asset": raw_asset,
        "financial_asset": financial_asset,
        "jetton_master": str(getattr(tx, "jetton_master", "") or ""),
        "amount_atomic": str(int(decision.amount_atomic)),
        "token_decimals": int(decision.atomic_decimals),
        "native_amount_atomic": str(native_atomic),
        "provider": "tonapi",
    }


def _incoming_from_transport_meta(
    row: Any,
    meta: dict[str, Any],
) -> IncomingTx | None:
    try:
        if int(meta.get("transport_version") or 0) < 2:
            return None
    except (TypeError, ValueError, OverflowError):
        # Corrupt legacy metadata follows the existing exact-refetch
        # path.
        return None
    raw_asset = str(meta.get("asset") or "").upper()
    if raw_asset not in {"TON", "JETTON"}:
        return None
    try:
        native_amount = external_amount_from_atomic(
            "TON", meta["native_amount_atomic"]
        )
        asset_atomic = int(str(meta["amount_atomic"]))
    except (KeyError, ValueError):
        return None
    if asset_atomic < 0 or (
        raw_asset == "TON" and asset_atomic != native_amount.atomic
    ):
        return None
    return IncomingTx(
        tx_hash=str(row[0]),
        from_address=str(row[1] or ""),
        to_address=str(row[2] or ""),
        amount=native_amount.display,
        memo=str(row[4] or ""),
        utime=int(row[5] or 0),
        asset=raw_asset,
        jetton_master=str(meta.get("jetton_master") or ""),
        amount_asset=(
            Decimal(asset_atomic)
            if raw_asset == "JETTON"
            else Decimal("0")
        ),
    )


async def _refetch_exact_incoming_tx(
    *,
    tx_hash: str,
    utime: int,
    provider_only=None,
) -> TonAPIEvent | None:
    (
        'Best-effort authoritative refetch for legacy rows lacking '
        'transport metadata.'
    )
    if not TON_MAIN_WALLET:
        return None
    event = await lookup_exact_sdk_incoming(
        TON_MAIN_WALLET, tx_hash, **(
            {'provider_only': provider_only} if provider_only else {}
        )
    )
    if event is not None and utime and event.utime != utime:
        raise ValueError(
            "stored TON operation time does not match the receiver"
        )
    return event


async def _ton_log_upsert(
    db: AsyncSession,
    *,
    tx: IncomingTx | TonAPIEvent,
    status: str,
    note: str | None = None,
    next_retry_at: datetime | None = None,
    credited_global_id: str | None = None,
    credited_efhc: Decimal | None = None,
) -> tuple[datetime, datetime | None]:
    (
        'Upsert TON inbox и вернуть неизменяемые first-seen/trusted '
        'time.'
    )

    trusted_operation_at = trusted_datetime_from_unix(
        int(getattr(tx, "utime", 0) or 0)
    )
    transport_meta = _transport_meta_for_tx(tx)
    if credited_global_id is not None and credited_efhc is not None:
        transport_meta["credited_efhc"] = format(credited_efhc, "f")
        transport_meta["deposit_purpose"] = "direct_efhc_jetton_deposit"
    result = await crud.upsert_ton_inbox(
        db,
        {
            "tx_hash": tx.tx_hash,
            "from_addr": _norm_addr(tx.from_address),
            "to_addr": _norm_addr(tx.to_address),
            "amount": str(d8(tx.amount)),
            "memo": (tx.memo or "").strip(),
            "status": status,
            "is_error": status.startswith("error"),
            "note": (note or None),
            "next_retry_at": next_retry_at,
            "trusted_operation_at": trusted_operation_at,
            "transport_meta": json.dumps(transport_meta),
            "resolved_global_id": _global_id_db(credited_global_id)
            if credited_global_id is not None
            else None,
        },
    )
    row = result.first()
    if row is None:
        raise RuntimeError("ton_inbox_upsert_returning_missing")
    return row[0], row[1]


async def _ton_log_time_evidence(
    db: AsyncSession,
    tx_hash: str,
) -> tuple[datetime, datetime | None] | None:
    """Прочитать только trusted-time evidence до replay decision."""
    row = await crud.read_ton_time_evidence(
        db,
        {"h": tx_hash},
    )
    rec = row.fetchone()
    if rec is None:
        return None
    return rec[0], rec[1]


async def _database_first_seen_now(db: AsyncSession) -> datetime:
    (
        'Получить trusted server first-seen без записи в financial '
        'state.'
    )
    row = await crud.read_database_time(db)
    value = row.scalar_one()
    if not isinstance(value, datetime):
        raise RuntimeError("TON_INBOX_SERVER_TIME_INVALID")
    if value.tzinfo is None or value.utcoffset() is None:
        raise RuntimeError("TON_INBOX_SERVER_TIME_NAIVE")
    return value.astimezone(UTC)


async def _ton_log_exists_final(db: AsyncSession, tx_hash: str) -> bool:
    """Проверка: транзакция уже в финальном статусе (read-through)."""
    row = await crud.read_ton_final_status(db, {"h": tx_hash})
    rec = row.fetchone()
    if not rec:
        return False
    return rec[0] in FINAL_STATUSES


@dataclass(frozen=True, slots=True)
class _WatcherOwner:
    global_id: str
    tg_id: int | None


async def _find_user_by_wallet(
    db: AsyncSession,
    addr: str,
) -> _WatcherOwner | None:
    """Разрешить verified wallet binding до canonical owner."""

    if not addr:
        return None
    row = await crud.read_verified_wallet_owner(
        db,
        {"wa": _norm_addr(addr)},
    )
    found = row.fetchone()
    if not found or found[0] is None:
        return None
    return _WatcherOwner(
        global_id=str(global_id_from_database(found[0])),
        tg_id=(int(found[1]) if found[1] is not None else None),
    )


async def _find_user_by_tg_id(
    db: AsyncSession,
    tg_id: int,
) -> _WatcherOwner | None:
    """Разрешить Telegram memo selector до canonical owner."""

    row = await crud.read_verified_telegram_owner(
        db,
        {"subject": str(int(tg_id))},
    )
    found = row.fetchone()
    if not found or found[0] is None:
        return None
    return _WatcherOwner(
        global_id=str(global_id_from_database(found[0])),
        tg_id=int(tg_id),
    )


async def _find_user_by_global_id(
    db: AsyncSession,
    global_id: str,
) -> _WatcherOwner | None:
    """Разрешить canonical memo selector без требования Telegram."""

    gid = _global_id_db(global_id)
    row = await crud.read_global_owner(
        db,
        {"global_id": gid},
    )
    found = row.fetchone()
    if not found:
        return None
    return _WatcherOwner(
        global_id=str(global_id_from_database(found[0])),
        tg_id=(int(found[1]) if found[1] is not None else None),
    )


async def _find_pending_order(
    db: AsyncSession,
    *,
    global_id: str,
    qty: int,
) -> int | None:
    (
        'Сохранённый compatibility helper старого SKU flow.\n\n    '
        'После финансового аудита 1/10 новый runtime НЕ использует '
        'поиск заказа\n    только по пользовательскому ``qty`` из '
        'MEMO: это недостаточное\n    settlement proof. Canonical '
        'реализация — PaymentIntent reconciliation с\n    exact '
        'asset/destination/amount. Helper не удаляется обычным '
        'cleanup,\n    потому что отсутствие caller не является '
        'delete-proof; удаление требует\n    отдельного решения и '
        'проверки исторических/import consumers.\n    '
    )
    row = await crud.read_legacy_pending_order(
        db,
        {
            "global_id": _global_id_db(global_id),
            "itype": ITEM_TYPE_EFHC_PACKAGE,
            "q": int(qty),
        },
    )
    r = row.fetchone()
    return int(r[0]) if r else None


async def _mark_order_paid_auto(
    db: AsyncSession,
    order_id: int,
    tx_hash: str,
) -> None:
    (
        'Compatibility helper старого прямого SKU auto-delivery.\n\n   '
        ' Новый payment runtime не вызывает его из legacy SKU MEMO. '
        'Canonical\n    PAID_AUTO выполняется внутри PaymentIntent '
        'reconciliation после всех\n    financial guards и global '
        'tx_hash claim. Сохраняется fail-closed как\n    historical '
        'compatibility surface; обычный cleanup не имеет права '
        'удалять.\n    '
    )
    res = await crud.mark_legacy_order_paid(
        db,
        {"oid": int(order_id), "h": tx_hash},
    )
    if getattr(res, "rowcount", 0) == 0:
        logger.warning(
            "PAID_AUTO update skipped (not PENDING): oid=%s",
            order_id,
        )


# =====================================================================
# Ядро обработки одной транзакции (read-through идемпотентность)
# =====================================================================


async def _dispatch_shop_notifications_after_settlement(
    db: AsyncSession,
) -> None:
    (
        'Best-effort delivery/marks in a separate post-financial '
        'transaction.'
    )
    from app.services.shop_order_notifications_service import (
        dispatch_shop_order_notifications,
    )

    try:
        await dispatch_shop_order_notifications(db, limit=25)
        await db.commit()
    except BaseException as exc:
        await db.rollback()
        if not isinstance(exc, Exception):
            raise
        logger.warning(
            "shop notification dispatch failed after settlement: %s",
            exc,
        )


async def process_incoming_tx(
    db: AsyncSession,
    tx: IncomingTx | TonAPIEvent,
) -> str:
    """
    Обрабатывает одну входящую TON/jetton транзакцию.

    Вход:
      • tx_hash, from_address, to_address, amount, memo, utime.

    Итог:
      • Статус из набора FINAL / ERROR_* / STATUS_PENDING_MAP.
      • Побочные эффекты:
          – запись/обновление efhc_core.ton_inbox_logs,
          – начисление EFHC (credit_user_from_bank),
          – перевод заказа в PAID_AUTO,
          – создание заявки NFT (PAID_PENDING_MANUAL).

    Идемпотентность:
      • UNIQUE(tx_hash) в ton_inbox_logs.
      • Повторные вызовы для одной и той же транзакции безопасны.
    """
    # Нормализуем адрес назначения и отфильтровываем «чужие» транзакции.
    to_addr = _norm_addr(getattr(tx, "to_address", ""))
    main_addr = _norm_addr(TON_MAIN_WALLET)
    if TON_MAIN_WALLET and to_addr != main_addr:
        # Мягкий skip: фиксировать в лог нет смысла, это не наш кошелёк.
        return "skip:not_our_wallet"

    parsed_transport = parse_payment_intent_transport_from_tx(tx=tx)
    transport = parsed_transport.decision
    # P0 order: trusted time -> 10-day barrier -> replay -> mutation ->
    # ledger.
    incoming_trusted_operation_at = trusted_datetime_from_unix(
        int(getattr(tx, "utime", 0) or 0)
    )
    time_evidence = await _ton_log_time_evidence(db, tx.tx_hash)
    if time_evidence is None:
        first_seen_at = await _database_first_seen_now(db)
        stored_trusted_operation_at = incoming_trusted_operation_at
    else:
        first_seen_at, stored_trusted_operation_at = time_evidence

    time_decision = validate_external_financial_execution(
        trusted_operation_at=stored_trusted_operation_at,
        server_first_seen_at=first_seen_at,
    )

    # Replay/final-status decision is intentionally after the time
    # barrier.
    if await _ton_log_exists_final(db, tx.tx_hash):
        logger.debug("[WATCHER] tx %s already finalized", tx.tx_hash)
        return "already_final"

    if not time_decision.allowed:
        status = (
            STATUS_EXPIRED_NO_CREDIT
            if time_decision.code
            in {CODE_EXECUTION_EXPIRED, CODE_FIRST_SEEN_EXPIRED}
            else STATUS_PENDING_MANUAL
        )
        await _ton_log_upsert(
            db,
            tx=tx,
            status=status,
            note=time_decision.code,
            next_retry_at=None,
        )
        return status

    if (
        stored_trusted_operation_at is not None
        and incoming_trusted_operation_at is not None
        and stored_trusted_operation_at != incoming_trusted_operation_at
    ):
        await _ton_log_upsert(
            db,
            tx=tx,
            status=STATUS_PENDING_MANUAL,
            note="TRUSTED_OPERATION_TIME_CONFLICT",
            next_retry_at=None,
        )
        return STATUS_PENDING_MANUAL

    # После успешных time/replay guards фиксируем/обновляем inbox state.
    await _ton_log_upsert(db, tx=tx, status=STATUS_RECEIVED)

    try:
        # 2.1) PaymentIntent payload (A+B) имеет приоритет.
        raw_memo = getattr(tx, "memo", "") or ""
        if transport.transport_kind == "jetton_transfer":
            envelope = parse_jetton_payload_envelope(
                memo=str(raw_memo),
                jetton_master=getattr(tx, "jetton_master", ""),
            )
            if not envelope.ok:
                ip = parse_intent_payload(str(raw_memo))
                if not ip:
                    await _record_unmatched_incoming(
                        db,
                        tx_hash=str(getattr(tx, "tx_hash", "")),
                        asset=transport.confirm_asset,
                        amount_asset=transport.amount_display,
                        from_address=str(
                            getattr(tx, "from_address", "")
                        ),
                        to_address=str(getattr(tx, "to_address", "")),
                        memo=str(raw_memo),
                        utime=int(getattr(tx, "utime", 0)),
                        reason=str(
                            envelope.reason or "jetton_envelope_invalid"
                        ),
                    )
                    await _ton_log_upsert(
                        db,
                        tx=tx,
                        status=STATUS_PENDING_MANUAL,
                        note=(
                            "Jetton envelope blocked: "
                            f"{envelope.reason}"
                        ),
                        next_retry_at=None,
                    )
                    return STATUS_PENDING_MANUAL
            else:
                ip = parse_intent_payload(
                    str(envelope.forward_payload or "")
                )
        else:
            ip = parse_intent_payload(str(raw_memo))
        if ip:
            memo_global_id = ip.get("global_id")
            memo_tg_id = ip.get("tg_id")
            if memo_global_id is not None:
                intent_owner = await _find_user_by_global_id(
                    db, str(memo_global_id)
                )
            elif memo_tg_id is not None:
                intent_owner = await _find_user_by_tg_id(
                    db, int(memo_tg_id)
                )
            else:
                intent_owner = None
            if intent_owner is None:
                await _ton_log_upsert(
                    db,
                    tx=tx,
                    status=STATUS_ERROR_USER,
                    note="Payment intent owner mapping not found",
                )
                return STATUS_ERROR_USER
            await _ton_log_upsert(db, tx=tx, status=STATUS_PARSED)
            transport_check = parsed_transport.check
            if not transport_check.ok:
                await _record_unmatched_incoming(
                    db,
                    tx_hash=str(getattr(tx, "tx_hash", "")),
                    asset=transport.confirm_asset,
                    amount_asset=transport.amount_display,
                    from_address=str(getattr(tx, "from_address", "")),
                    to_address=str(getattr(tx, "to_address", "")),
                    memo=str(getattr(tx, "memo", "")),
                    utime=int(getattr(tx, "utime", 0)),
                    reason=str(
                        transport_check.reason or "transport_invalid"
                    ),
                )
                await _ton_log_upsert(
                    db,
                    tx=tx,
                    status=STATUS_PENDING_MANUAL,
                    note=(
                        "Intent transport blocked: "
                        f"{transport_check.reason}"
                    ),
                    next_retry_at=None,
                )
                return STATUS_PENDING_MANUAL
            try:
                confirm_res = await _confirm_payment_intent(
                    db,
                    intent_id=int(ip["intent_id"]),
                    global_id=intent_owner.global_id,
                    provider_tg_id=intent_owner.tg_id,
                    purpose=str(ip["purpose"]),
                    payload=str(ip["payload"]),
                    tx_hash=str(getattr(tx, "tx_hash", "")),
                    amount_asset=transport.amount_display,
                    asset=transport.confirm_asset,
                    external_amount_atomic=transport.amount_atomic,
                    external_decimals=transport.atomic_decimals,
                    to_address=str(getattr(tx, "to_address", "")),
                    observed_payer_wallet=(
                        str(getattr(tx, "from_address", ""))
                        if str(ip["purpose"]) == "shop_external"
                        else None
                    ),
                    trusted_operation_at=time_decision.trusted_operation_at,
                    server_first_seen_at=time_decision.server_first_seen_at,
                    return_note=True,
                )
            except SQLAlchemyError:
                # Ошибка БД принадлежит root transaction owner:
                # дальнейший SQL
                # через эту сессию запрещён до rollback.
                raise
            except Exception:
                # Application failures may occur after an
                # intent/claim/ledger
                # write. The root owner must roll back, not persist
                # partial
                # settlement as a manual outcome.
                logger.exception(
                    "[WATCHER] intent confirmation failed for tx=%s",
                    getattr(tx, "tx_hash", "?"),
                )
                raise
            if isinstance(confirm_res, ConfirmPaymentResult):
                confirm_status = str(confirm_res.status)
                confirm_note = confirm_res.note
            else:
                confirm_status = str(confirm_res)
                confirm_note = None
            await _ton_log_upsert(
                db,
                tx=tx,
                status=confirm_status,
                note=confirm_note,
            )
            # The per-event use-case owns the successful settlement
            # commit.
            # Intent, claim, order, ledger and inbox status must become
            # durable
            # together. Notifications run only AFTER that financial
            # commit.
            if confirm_note is None and confirm_status in {
                STATUS_CREDITED,
                STATUS_PAID_AUTO,
                STATUS_PENDING_MANUAL,
            }:
                await db.commit()
                if str(ip["purpose"]) == "shop_external":
                    await _dispatch_shop_notifications_after_settlement(
                        db
                    )
            return confirm_status

        # 3) Идентификация: приоритет у привязанного кошелька.
        found_by_wallet = False
        owner = await _find_user_by_wallet(db, tx.from_address)
        if owner is not None:
            found_by_wallet = True

        kind: str = "bad"
        params: dict[str, int | str] = {}

        # 3.0) КАНОН: автоначисление без MEMO допускается
        # ТОЛЬКО для входящих EFHC (jetton) и только если
        # from_address имеет активную и verified binding в
        # wallet_bindings.
        # Для TON/чужих jetton: без MEMO — не начисляем.
        memo_s = str(getattr(tx, "memo", "") or "").strip()
        if found_by_wallet and not memo_s:
            if transport.transport_kind == "efhc_jetton":
                amt = efhc_from_jetton_atomic(
                    transport.amount_atomic,
                    transport.atomic_decimals,
                )
                if amt > 0 and owner is not None:
                    claim = await claim_tx_hash_settlement(
                        db,
                        tx_hash=str(tx.tx_hash),
                        purpose="watcher_efhc_jetton_nomemo",
                        global_id=owner.global_id,
                        trusted_operation_at=time_decision.trusted_operation_at,
                        server_first_seen_at=time_decision.server_first_seen_at,
                    )
                    if not claim.can_continue:
                        await _ton_log_upsert(
                            db,
                            tx=tx,
                            status=STATUS_PENDING_MANUAL,
                            note="Global tx_hash settlement уже занят",
                            next_retry_at=None,
                        )
                        return STATUS_PENDING_MANUAL
                    await credit_user_from_bank_nocommit(
                        db=db,
                        global_id=_global_id_db(owner.global_id),
                        amount_efhc=amt,
                        reason="efhc_jetton_nomemo_wallet_bound",
                        idempotency_key=(
                            f"jetton:efhc:nomemo:{tx.tx_hash}"
                        ),
                    )
                    await _ton_log_upsert(
                        db,
                        tx=tx,
                        status=STATUS_CREDITED,
                        note="EFHC jetton nomemo wallet-bound",
                        credited_global_id=owner.global_id,
                        credited_efhc=amt,
                    )
                    await db.commit()
                    return STATUS_CREDITED

                await _ton_log_upsert(
                    db,
                    tx=tx,
                    status=STATUS_PENDING_MANUAL,
                    note="EFHC jetton nomemo amount<=0",
                    next_retry_at=None,
                )
                return STATUS_PENDING_MANUAL

            await _ton_log_upsert(
                db,
                tx=tx,
                status=STATUS_ERROR_MEMO,
                note="No memo but asset is not EFHC jetton",
                next_retry_at=None,
            )
            return "skip:nomemo_not_efhc"

        # 3.0b) Если MEMO пустой и кошелёк НЕ привязан к пользователю,
        # то это «вне бота» и без идентификации. По канону — игнор.
        # Никаких начислений и никаких unmatched-записей.
        if not memo_s and owner is None:
            await _ton_log_upsert(
                db,
                tx=tx,
                status=STATUS_ERROR_USER,
                note="No memo and wallet is not bound: ignored",
                next_retry_at=None,
            )
            return "skip:nomemo_unbound"

        if owner is None:
            # Нет привязки кошелька → пробуем MEMO
            kind, params = _parse_memo(getattr(tx, "memo", "") or "")
            if kind == "bad":
                await _record_unmatched_incoming(
                    db,
                    tx_hash=str(getattr(tx, "tx_hash", "")),
                    asset=transport.confirm_asset,
                    amount_asset=transport.amount_display,
                    from_address=str(getattr(tx, "from_address", "")),
                    to_address=str(getattr(tx, "to_address", "")),
                    memo=str(getattr(tx, "memo", "")),
                    utime=int(getattr(tx, "utime", 0)),
                    reason="unmatched_payload",
                )
                await _ton_log_upsert(
                    db,
                    tx=tx,
                    status=STATUS_PENDING_MANUAL,
                    note="Unrecognized MEMO (pending manual)",
                    next_retry_at=None,
                )
                return STATUS_PENDING_MANUAL

            memo_global_id = params.get("global_id")
            tg_id_from_memo = params.get("tg_id")
            if memo_global_id is not None:
                owner = await _find_user_by_global_id(
                    db, str(memo_global_id)
                )
            elif tg_id_from_memo is not None:
                owner = await _find_user_by_tg_id(
                    db, int(tg_id_from_memo)
                )
            else:
                await _ton_log_upsert(
                    db,
                    tx=tx,
                    status=STATUS_ERROR_USER,
                    note="Missing owner selector in memo",
                    next_retry_at=None,
                )
                return STATUS_ERROR_USER

        # Если и сейчас не нашли пользователя — это ошибка данных.
        if owner is None:
            await _ton_log_upsert(
                db,
                tx=tx,
                status=STATUS_ERROR_USER,
                note="User not found by wallet/memo",
                next_retry_at=None,
            )
            return STATUS_ERROR_USER

        bound_global_id = owner.global_id

        # 4) Разбор MEMO, если ещё не сделали (user найден по кошельку).
        if kind == "bad":
            kind, params = _parse_memo(getattr(tx, "memo", "") or "")

        memo_global_id = params.get("global_id")
        try:
            resolve_canonical_deposit_owner(
                bound_global_id=bound_global_id,
                memo_global_id=(
                    str(memo_global_id)
                    if memo_global_id is not None else None
                ),
            )
        except DepositOwnerConflict:
            await _ton_log_upsert(
                db,
                tx=tx,
                status=STATUS_ERROR_USER,
                note=DEPOSIT_OWNER_CONFLICT_NOTE,
                next_retry_at=None,
            )
            return STATUS_ERROR_USER

        await _ton_log_upsert(db, tx=tx, status=STATUS_PARSED)

        # 5) Ветвление по типу MEMO
        if kind == "sku_efhc":
            # Legacy/canonical SKU MEMO содержит пользовательский qty и
            # поэтому НЕ является доказательством стоимости покупки.
            # Автодоставка разрешена только через PaymentIntent payload,
            # обработанный выше canonical reconciliation: там сверяются
            # PENDING+TTL, asset, destination и exact expected amount.
            # Старый SKU/BUY MEMO сохраняется как read-through формат,
            # но
            # никогда самостоятельно не переводит заказ в PAID_AUTO и не
            # вызывает credit_user_from_bank.
            await _record_unmatched_incoming(
                db,
                tx_hash=str(getattr(tx, "tx_hash", "")),
                asset=transport.confirm_asset,
                amount_asset=transport.amount_display,
                from_address=str(getattr(tx, "from_address", "")),
                to_address=str(getattr(tx, "to_address", "")),
                memo=str(getattr(tx, "memo", "")),
                utime=int(getattr(tx, "utime", 0)),
                reason="legacy_sku_efhc_requires_payment_intent",
            )
            await _ton_log_upsert(
                db,
                tx=tx,
                status=STATUS_PENDING_MANUAL,
                note=(
                    "Legacy SKU EFHC не является settlement proof; "
                    "требуется подтверждаемый PaymentIntent"
                ),
                next_retry_at=None,
            )
            return STATUS_PENDING_MANUAL

        elif kind == "sku_nft":
            # Legacy routing identifies an account, not a paid order.
            # Never create an issuance request without canonical proof.
            await _record_unmatched_incoming(
                db,
                tx_hash=str(getattr(tx, "tx_hash", "")),
                asset=transport.confirm_asset,
                amount_asset=transport.amount_display,
                from_address=str(getattr(tx, "from_address", "")),
                to_address=str(getattr(tx, "to_address", "")),
                memo=str(getattr(tx, "memo", "")),
                utime=int(getattr(tx, "utime", 0)),
                reason="legacy_sku_nft_requires_payment_intent",
            )
            await _ton_log_upsert(
                db,
                tx=tx,
                status=STATUS_PENDING_MANUAL,
                note="legacy_sku_nft_requires_payment_intent",
                next_retry_at=None,
            )
            return STATUS_PENDING_MANUAL

        elif kind == "simple_efhc":
            # 5.4) Direct deposit: EFHC jetton -> EFHCm строго 1:1.
            # Native TON с EFHC:<tg_id> не является deposit.
            # Его нельзя конвертировать через shop pricing.
            if transport.transport_kind != "efhc_jetton":
                await _record_unmatched_incoming(
                    db,
                    tx_hash=str(getattr(tx, "tx_hash", "")),
                    asset=transport.confirm_asset,
                    amount_asset=transport.amount_display,
                    from_address=str(getattr(tx, "from_address", "")),
                    to_address=str(getattr(tx, "to_address", "")),
                    memo=str(getattr(tx, "memo", "")),
                    utime=int(getattr(tx, "utime", 0)),
                    reason="direct_deposit_requires_efhc_jetton",
                )
                await _ton_log_upsert(
                    db,
                    tx=tx,
                    status=STATUS_PENDING_MANUAL,
                    note=(
                        "Direct deposit blocked: asset is not "
                        "EFHC jetton"
                    ),
                    next_retry_at=None,
                )
                return STATUS_PENDING_MANUAL

            direct_amount = efhc_from_jetton_atomic(
                transport.amount_atomic,
                transport.atomic_decimals,
            )
            raw_external_efhc = direct_amount
            rounding_dust = Decimal("0")
            if direct_amount <= 0:
                await _ton_log_upsert(
                    db,
                    tx=tx,
                    status=STATUS_PENDING_MANUAL,
                    note="Direct EFHC jetton amount must be positive",
                    next_retry_at=None,
                )
                return STATUS_PENDING_MANUAL

            claim = await claim_tx_hash_settlement(
                db,
                tx_hash=str(tx.tx_hash),
                purpose="watcher_efhc_jetton_direct",
                global_id=bound_global_id,
                trusted_operation_at=time_decision.trusted_operation_at,
                server_first_seen_at=time_decision.server_first_seen_at,
            )
            if not claim.can_continue:
                await _ton_log_upsert(
                    db,
                    tx=tx,
                    status=STATUS_PENDING_MANUAL,
                    note="Global tx_hash settlement уже занят",
                    next_retry_at=None,
                )
                return STATUS_PENDING_MANUAL

            await credit_user_from_bank_nocommit(
                db=db,
                global_id=_global_id_db(bound_global_id),
                amount_efhc=direct_amount,
                reason="efhc_external_deposit",
                idempotency_key=f"jetton:efhc:direct:{tx.tx_hash}",
                meta={
                    "raw_external_efhc": str(raw_external_efhc),
                    "credited_external_efhc": str(direct_amount),
                    "rounding_dust_efhc": str(rounding_dust),
                    "external_rounding": "D8_EXACT",
                    "tx_hash": str(tx.tx_hash),
                },
            )
            await _ton_log_upsert(
                db,
                tx=tx,
                status=STATUS_CREDITED,
                note="Direct EFHC jetton credited to EFHCm 1:1",
                credited_global_id=bound_global_id,
                credited_efhc=direct_amount,
            )
            await db.commit()
            return STATUS_CREDITED

        else:
            # Неподдерживаемый формат:
            # • если user найден по кошельку, это не ошибка MEMO,
            #   а "неразобранный кейс" → pending manual
            if found_by_wallet:
                await _record_unmatched_incoming(
                    db,
                    tx_hash=str(getattr(tx, "tx_hash", "")),
                    asset=transport.confirm_asset,
                    amount_asset=transport.amount_display,
                    from_address=str(getattr(tx, "from_address", "")),
                    to_address=str(getattr(tx, "to_address", "")),
                    memo=str(getattr(tx, "memo", "")),
                    utime=int(getattr(tx, "utime", 0)),
                    reason="unsupported_memo_wallet_bound",
                )
                await _ton_log_upsert(
                    db,
                    tx=tx,
                    status=STATUS_PENDING_MANUAL,
                    note=(
                        "Unsupported memo for wallet-bound user: "
                        f"{kind}"
                    ),
                    next_retry_at=None,
                )
                return STATUS_PENDING_MANUAL

            await _ton_log_upsert(
                db,
                tx=tx,
                status=STATUS_ERROR_MEMO,
                note=f"Unsupported kind {kind}",
                next_retry_at=None,
            )
            return STATUS_ERROR_MEMO

    except Exception:
        # Не продолжаем SQL в сессии, которая могла перейти в состояние
        # aborted.
        # Владелец root-транзакции планировщика выполняет rollback и
        # retry/backoff.
        logger.exception(
            "[WATCHER] process tx failed %s",
            getattr(tx, "tx_hash", "?"),
        )
        raise


# =====================================================================
# Высокоуровневые циклы: чтение из TON API и догон «хвостов»
# =====================================================================


async def process_incoming_payments(
    db: AsyncSession,
    *,
    limit: int = 1000,
    since_utime: int | None = None,
    until_utime: int | None = None,
    provider_only: str | None = None,
    work_budget=None,
    positive_only: bool = False,
) -> dict[str, int]:
    (
        'Bounded reconcile or single-provider submission pass through '
        'existing SDKs.'
    )
    from app.core.database_core import db_session
    from app.domain.ton_provider_schedule import (
        Provider,
        ProviderPassBudget,
        ProviderProgress,
    )
    from app.integrations.ton_sdk_incoming import (
        configured_jetton_masters,
        open_provider_reader,
    )
    from app.integrations.ton_sdk_provider_pass import (
        collect_account_state_candidates,
        collect_provider_attested_windows,
        resolve_settlement_references,
        run_provider_pass,
    )

    if not TON_MAIN_WALLET:
        return {"error_network": 1}
    from app.domain.ton_provider_schedule import (
        PERIOD_SEC,
        PHASE_RESERVE_SEC,
    )

    wallet = canonicalize_ton_address(TON_MAIN_WALLET)
    network = get_settings().TON_NETWORK
    masters = configured_jetton_masters()
    if provider_only not in (None, "tonapi", "toncenter"):
        raise ValueError("invalid TON provider")
    window_end = int(_now_utc().timestamp()) - (
        0 if provider_only else PHASE_RESERVE_SEC
    )
    if until_utime is not None:
        if type(until_utime) is not int or not 0 < until_utime <= window_end:
            raise ValueError('invalid bounded incoming window')
        window_end = until_utime
    window_start = (
        window_end - PERIOD_SEC
        if since_utime is None
        else max(0, int(since_utime))
    )
    if window_start >= window_end:
        return {"error_network_retry": 1}
    page_limit = min(1000, max(1, int(limit)))
    max_pages = max(1, (int(limit) + page_limit - 1) // page_limit)
    budget = work_budget or ProviderPassBudget.start()
    scopes = {
        cap: ProviderProgress(window_start, window_end)
        for cap in ("native", "jetton")
    }
    selected = None
    providers: tuple[Provider, ...] = (
        ("tonapi",)
        if provider_only == "tonapi"
        else ("toncenter",)
        if provider_only == "toncenter"
        else ("tonapi", "toncenter")
    )
    for provider in providers:
        try:
            async with open_provider_reader(
                provider, budget=budget
            ) as reader:
                result = await run_provider_pass(
                    reader,
                    provider=provider,
                    network=network,
                    wallet=wallet,
                    masters=masters,
                    progress=scopes,
                    limit=page_limit,
                    max_pages=max_pages,
                    budget=budget,
                    confirm_empty_after_budget=positive_only,
                )
                if set(result.scans) != set(scopes):
                    continue
                # An absent USDT index can be distinguished from a
                # failed scan
                # only by the existing proof of zero operations for this
                # window.
                if (
                    not positive_only
                    and set(result.errors) == {"wallet:USDT"}
                    and not result.admission_closed
                    and all(
                        scan.exhausted for scan in result.scans.values()
                    )
                ):
                    try:
                        await collect_account_state_candidates(
                            reader,
                            result,
                            network=network,
                            wallet=wallet,
                            masters=masters,
                            budget=budget,
                        )
                        await collect_provider_attested_windows(
                            reader,
                            result,
                            network=network,
                            wallet=wallet,
                            masters=masters,
                            progress=scopes,
                            budget=budget,
                            max_transactions=min(
                                10000, page_limit * max_pages
                            ),
                        )
                    except (KeyError, ValueError, RuntimeError):
                        logger.warning(
                            "TON SDK %s USDT window remains unproven",
                            provider,
                        )
                refs = await resolve_settlement_references(
                    reader,
                    result,
                    wallet=wallet,
                    masters=masters,
                    budget=budget,
                )
        except Exception as exc:
            logger.warning(
                "TON SDK %s history unavailable: %s",
                provider,
                type(exc).__name__,
            )
            continue
        # A recent sweep is positive discovery, never coverage proof.
        # An unindexed USDT wallet remains unknown for historical proof.
        positive_read = (
            positive_only and not result.admission_closed
            and set(result.scans) == set(scopes)
            and all(scan.exhausted for scan in result.scans.values())
            and set(result.errors) <= {'wallet:USDT'}
            and result.errors.get('wallet:USDT') in (
                None, 'TONAPINotFoundError', 'JettonWalletNotIndexed'
            )
        )
        complete = positive_read or result.complete_scan or (
            not result.admission_closed
            and set(result.provider_attested_windows)
            == {"native", "EFHC", "USDT"}
            and "zero_operation_evidence"
            in result.provider_attested_windows["USDT"]
        )
        if complete:
            selected = result, refs, True
            break
        if selected is None or len(refs) > len(selected[1]):
            selected = result, refs, False
        if not budget.admission_open:
            break

    if selected is None:
        return {"error_network": 1}
    result, refs, complete = selected
    stats = await settle_sdk_verified_observations(
        result,
        references=refs,
        session_factory=db_session,
        require_resolved=True,
    )
    if positive_only and any(
        scan.reason in {'page_budget', 'boundary_saturated'}
        for scan in result.scans.values()
    ):
        stats['discovery_window_saturated'] = 1
    if not complete:
        stats["error_network_retry"] = (
            stats.get("error_network_retry", 0) + 1
        )
    unresolved = stats.pop("unresolved", 0)
    if unresolved:
        stats["error_retry"] = stats.get("error_retry", 0) + unresolved
    return stats


async def _mark_legacy_transport_pending_manual(
    db: AsyncSession,
    *,
    tx_hash: str,
    note: str,
) -> None:
    (
        'Fail closed for legacy rows whose original transport cannot '
        'be rebuilt.'
    )
    await crud.mark_legacy_transport_manual(
        db,
        {
            "status": STATUS_PENDING_MANUAL,
            "note": note,
            "tx_hash": str(tx_hash),
        },
    )


class LegacyTransportRetryPending(RuntimeError):
    """A failed upstream lookup was recorded for a subsequent retry."""


def _reconstruct_retry_row(row: Any) -> IncomingTx | TonAPIEvent | None:
    meta = row[6] if len(row) > 6 else None
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:
            meta = {}
    if isinstance(meta, dict):
        return _incoming_from_transport_meta(row, meta)
    return None


async def _retry_row_to_tx(
    db: AsyncSession, row: Any, *, provider_only=None,
    prefetched: tuple[bool, TonAPIEvent | None] | None = None,
) -> IncomingTx | TonAPIEvent | None:
    reconstructed = _reconstruct_retry_row(row)
    if reconstructed is not None:
        return reconstructed
    try:
        if prefetched is None:
            refetched = await _refetch_exact_incoming_tx(
                tx_hash=str(row[0]), utime=int(row[5] or 0), **(
                    {'provider_only': provider_only} if provider_only else {}
                )
            )
        else:
            if not prefetched[0]:
                raise LegacyTransportRetryPending
            refetched = prefetched[1]
        if provider_only and refetched is None:
            # One index miss cannot prove historical absence.
            raise LegacyTransportRetryPending
    except Exception:
        logger.warning("watcher legacy retry refetch deferred")
        # An unavailable upstream is not evidence that the payment
        # cannot
        # be reconstructed. Keep the existing row eligible for bounded
        # retry.
        tx_hash = str(row[0])
        retries = await _get_inbox_retries_count(db, tx_hash=tx_hash)
        await crud.mark_legacy_transport_retry(
            db,
            {
                "tx_hash": tx_hash,
                "status": STATUS_ERROR_NET,
                "note": (
                    'LEGACY_TRANSPORT_METADATA_MISSING_REFETCH_FAILED'
                ),
                "next_retry_at": _now_utc()
                + _retry_backoff_delay(retries + 1),
            },
        )
        raise LegacyTransportRetryPending from None
    if refetched is None:
        await _mark_legacy_transport_pending_manual(
            db,
            tx_hash=str(row[0]),
            note="LEGACY_TRANSPORT_METADATA_MISSING_REFETCH_NOT_FOUND",
        )
        return None
    return refetched


async def reprocess_unfinished_logs(
    db: AsyncSession,
    *,
    limit: int = 500,
    provider_only=None,
) -> dict[str, int]:
    (
        'Повторить non-final rows, сохраняя exact transport '
        'asset/master/atomic amount.'
    )
    stats: dict[str, int] = {}
    result = await crud.read_retry_candidates(
        db,
        {
            "s1": STATUS_CREDITED,
            "s2": STATUS_PAID_AUTO,
            "s3": STATUS_NFT_MANUAL,
            "s4": STATUS_PENDING_MANUAL,
            "s5": STATUS_EXPIRED_NO_CREDIT,
            "lim": int(limit),
        },
    )
    for row in result.fetchall():
        try:
            tx = await _retry_row_to_tx(db, row, **(
                {'provider_only': provider_only} if provider_only else {}
            ))
        except LegacyTransportRetryPending:
            stats[STATUS_ERROR_NET] = stats.get(STATUS_ERROR_NET, 0) + 1
            continue
        if tx is None:
            stats[STATUS_PENDING_MANUAL] = (
                stats.get(STATUS_PENDING_MANUAL, 0) + 1
            )
            continue
        status = await process_incoming_tx(db, tx)
        stats[status] = stats.get(status, 0) + 1
    return stats


async def run_queued_inbox_retry(provider, *, limit: int = 20) -> dict[str, int]:
    """Read, verify outside DB, then process exact current row and commit."""
    from app.core.database_core import db_session

    async with db_session() as read_db:
        rows = (await crud.read_retry_candidates(
            read_db,
            {
                "s1": STATUS_CREDITED, "s2": STATUS_PAID_AUTO,
                "s3": STATUS_NFT_MANUAL, "s4": STATUS_PENDING_MANUAL,
                "s5": STATUS_EXPIRED_NO_CREDIT, "lim": int(limit),
            },
        )).fetchall()
    stats: dict[str, int] = {}
    for row in rows:
        prefetched: tuple[bool, TonAPIEvent | None] = (True, None)
        if _reconstruct_retry_row(row) is None:
            try:
                prefetched = (True, await _refetch_exact_incoming_tx(
                    tx_hash=str(row[0]), utime=int(row[5] or 0),
                    provider_only=provider,
                ))
            except Exception:
                prefetched = (False, None)
        async with db_session() as db:
            current = (await crud.read_retry_tx(
                db, {"h": str(row[0])},
            )).fetchone()
            if current is None or tuple(current) != tuple(row):
                # An updated row remains eligible under its own durable
                # status; don't apply stale legacy transport.
                continue
            try:
                tx = await _retry_row_to_tx(
                    db, current, provider_only=provider,
                    prefetched=prefetched,
                )
            except LegacyTransportRetryPending:
                status = STATUS_ERROR_NET
            else:
                status = STATUS_PENDING_MANUAL if tx is None else (
                    await process_incoming_tx(db, tx)
                )
            await db.commit()
        stats[status] = stats.get(status, 0) + 1
    return stats


# =====================================================================
# Утилиты для админских задач: сверка по времени и по tx_hash
# =====================================================================


async def reconcile_last_hours(
    db: AsyncSession,
    *,
    hours: int = 24,
    limit: int = 500,
) -> dict[str, int]:
    (
        'Replay a bounded SDK window without advancing the scheduled '
        'checkpoints.'
    )
    since = int((_now_utc() - timedelta(hours=hours)).timestamp())
    return await process_incoming_payments(
        db,
        limit=int(limit),
        since_utime=since,
    )


async def reprocess_single_tx(db: AsyncSession, tx_hash: str) -> str:
    (
        'Повторить exact tx по сохранённому v2 transport metadata или '
        'refetch.'
    )
    from app.core.database_core import db_session

    async with db_session() as read_db:
        snapshot = (await crud.read_retry_tx(
            read_db, {"h": tx_hash},
        )).fetchone()
    prefetched: tuple[bool, TonAPIEvent | None] = (False, None)
    if snapshot is not None and _reconstruct_retry_row(snapshot) is None:
        try:
            prefetched = (True, await _refetch_exact_incoming_tx(
                tx_hash=str(snapshot[0]), utime=int(snapshot[5] or 0),
            ))
        except Exception:
            pass
    row = (await crud.read_retry_tx(db, {"h": tx_hash})).fetchone()
    if not row:
        return "not_found"
    # Exact materialized row must still match the outside-transaction
    # legacy lookup. A current materialized row can always use its own local proof.
    if snapshot is None or tuple(snapshot) != tuple(row):
        prefetched = (False, None)
    try:
        tx = await _retry_row_to_tx(db, row, prefetched=prefetched)
    except LegacyTransportRetryPending:
        return STATUS_ERROR_NET
    if tx is None:
        return STATUS_PENDING_MANUAL
    return await process_incoming_tx(db, tx)


# =====================================================================
# Direct EFHC deposits use exact Jetton D8 and independent wallet/MEMO
# ownership. Shop payments use immutable D2 price / native atomic
# intent.
# Shared global tx_hash claim and BANK/USER ledger do not merge the
# services.
# Successful per-event settlement commits only after final inbox state.
# Unexpected errors propagate to the caller for rollback; bounded
# retries
# preserve original transport evidence. NFT delivery remains manual.
# =====================================================================


async def _settle_recent_provider_tail(
    reader,
    *,
    provider,
    network,
    wallet,
    masters,
    progress,
    window_start: int,
    window_end: int,
    limit: int,
    max_pages: int,
    budget,
):
    """Settle fresh evidence without claiming uncovered history."""
    from app.core.database_core import db_session
    from app.domain.ton_provider_schedule import (
        PHASE_RESERVE_SEC,
        REQUEST_ADMISSION_SEC,
        ProviderPassBudget,
        ProviderProgress,
    )
    from app.integrations.ton_sdk_provider_pass import (
        resolve_settlement_references,
        run_provider_pass,
    )

    oldest_end = min(state.window_end for state in progress.values())
    if oldest_end >= window_end:
        return None
    start = max(window_start, oldest_end - PHASE_RESERVE_SEC)
    # Bound recent discovery within the original provider budget. Keep
    # sufficient admission time for the durable historical pass.
    recent_budget = ProviderPassBudget(
        min(
            budget.started_at,
            budget.clock() - (
                REQUEST_ADMISSION_SEC - PHASE_RESERVE_SEC
            ),
        ),
        budget.clock,
    )
    recent = {
        cap: ProviderProgress(start, window_end) for cap in progress
    }
    diagnostic: dict[str, Any] = {
        "window_start": start,
        "window_end": window_end,
        "coverage_proven": False,
    }
    try:
        result = await run_provider_pass(
            reader,
            provider=provider,
            network=network,
            wallet=wallet,
            masters=masters,
            progress=recent,
            limit=limit,
            max_pages=min(max_pages, 2),
            budget=recent_budget,
        )
        # Individual canonical evidence can settle even if another
        # asset's history is unproven. Never attest this recent range
        # or stage a cursor from this opportunistic recovery pass.
        references = await resolve_settlement_references(
            reader,
            result,
            wallet=wallet,
            masters=masters,
            budget=recent_budget,
        )
        counts = await settle_sdk_verified_observations(
            result,
            references=references,
            session_factory=db_session,
            require_resolved=True,
        )
        diagnostic.update({
            "status": (
                "checked"
                if result.complete_scan
                and not counts.get("unresolved")
                and watcher_retry_error(counts) is None
                else "partial"
            ),
            "settlement_results": counts,
            "scans": {
                cap: {
                    "exhausted": scan.exhausted,
                    "reason": scan.reason,
                    "count": len(scan.records),
                }
                for cap, scan in result.scans.items()
            },
            "error_count": len(result.errors),
            "admission_closed": result.admission_closed,
        })
    except Exception as exc:
        logger.warning(
            "TON SDK %s recent tail check failed: %s",
            provider,
            type(exc).__name__,
        )
        diagnostic.update({
            "status": "error",
            "error": type(exc).__name__,
        })
    return diagnostic


async def run_sdk_candidate_pass(
    *,
    provider,
    slot: int,
    window_start: int,
    window_end: int,
    limit: int,
    max_pages: int,
    budget=None,
    settlement_references: tuple[TonAPIEvent, ...] | None = None,
    resolve_references: bool = False,
    qualification_anchors=None,
    collect_state_candidates: bool = False,
    account_state_snapshot_seqno: int | None = None,
    qualify_attested_window: bool = False,
    settlement_tx_hash: str | None = None,
    runtime: bool = False,
    queued_history: bool = False,
):
    (
        'Explicit SDK qualification; optional isolated financial '
        'execution.\n\n    A provider-specific advisory guard survives '
        'independent work sessions.\n    Initial uncovered progress '
        'and accounted continuations are persisted in\n    existing '
        'app_settings. Only exact committed historical Inbox/claim '
        'readback\n    can stage a cursor or head replay; no coverage '
        'or completed slot advance.\n    Isolated CI callers may '
        'supply independently captured compatibility references\n    '
        'or resolve them through the same provider SDK before running '
        'the financial service.\n    Supplied CI anchor fixtures also '
        'exercise the isolated window completion CAS.\n    Explicit CI '
        'qualification can use independently attested provider windows '
        'for that CAS.\n    When combined with settlement, only '
        'incoming observations matched by those windows can settle.\n  '
        '  An exact settlement replay reads one independently resolved '
        'receiver without updating provider progress.\n    Historical '
        'state collection can request a specific finalized masterchain '
        'block.\n    Runtime scheduling uses this same path with live '
        'provider evidence.\n    '
    )
    from app.core.database_core import db_session
    from app.domain.ton_provider_schedule import (
        ProviderPassBudget,
        ProviderProgress,
        ProviderScope,
        latest_due_slot,
    )
    from app.integrations.ton_sdk_provider_pass import (
        attested_settlement_observations,
        collect_account_state_candidates,
        collect_isolated_window_evidence,
        collect_provider_attested_windows,
        resolve_settlement_references,
        run_provider_pass,
    )
    from app.integrations.ton_sdk_transport import (
        open_tonapi_reader,
        open_toncenter_reader,
    )
    from app.services import (
        scheduler_maintenance_service as maintenance,
    )

    if latest_due_slot(provider, slot) != slot:
        raise ValueError("invalid provider slot")
    if queued_history and not runtime:
        raise ValueError('queued history requires live runtime proof')
    if (
        account_state_snapshot_seqno is not None
        and not collect_state_candidates
    ):
        raise ValueError(
            
                'a historical account state snapshot requires state '
                'collection'
            
        )
    if qualify_attested_window and (
        not collect_state_candidates
        or qualification_anchors is not None
    ):
        raise ValueError(
            
                'attested window qualification requires provider state '
                'without fixture anchors'
            
        )
    cfg = get_settings()
    if resolve_references and settlement_references is not None:
        raise ValueError("choose one settlement reference source")
    if runtime:
        if (
            settlement_references is not None
            or qualification_anchors is not None
            or settlement_tx_hash is not None
            or account_state_snapshot_seqno is not None
        ):
            raise ValueError(
                "runtime Watcher uses live SDK evidence only"
            )
        resolve_references = collect_state_candidates = True
    elif (
        resolve_references
        or settlement_references is not None
        or qualification_anchors is not None
        or qualify_attested_window
    ) and cfg.ENV != "ci":
        raise RuntimeError(
            "SDK financial qualification requires isolated CI"
        )
    receiver_hash = None
    if settlement_tx_hash is not None:
        if (
            not qualify_attested_window
            or not resolve_references
            or account_state_snapshot_seqno is None
        ):
            raise ValueError(
                
                    'exact settlement replay requires pinned provider '
                    'evidence and SDK references'
                
            )
        from app.integrations.ton_sdk_evidence import hash_bytes

        receiver_hash = hash_bytes(settlement_tx_hash).hex()
    network = cfg.TON_NETWORK
    wallet = canonicalize_ton_address(cfg.TON_MAIN_WALLET)
    masters = {
        "EFHC": canonicalize_ton_address(
            cfg.EFHC_JETTON_MASTER_ADDRESS
        ),
        "USDT": canonicalize_ton_address(
            cfg.USDT_JETTON_MASTER_ADDRESS
        ),
    }
    if len(set(masters.values())) != 2:
        raise ValueError("ambiguous Jetton master configuration")
    scopes = {
        cap: ProviderScope(network, provider, wallet, cap)
        for cap in ("native", "jetton")
    }
    scope = scopes["native"]
    budget = budget or ProviderPassBudget.start()
    opener = (
        open_tonapi_reader
        if provider == "tonapi"
        else open_toncenter_reader
    )
    api_key = await resolve_ton_provider_key(provider)
    async with db_session() as lock_db:
        try:
            # The live queue owns one durable lease/provider; preserve
            # the isolated/legacy guard without a DB xact over live HTTP.
            if not queued_history:
                acquired = await maintenance.try_ton_advisory_lock(
                    lock_db, *scope.advisory_keys
                )
                if not acquired.scalar_one():
                    return None
            if receiver_hash is not None:
                progress = {
                    cap: ProviderProgress(window_start, window_end)
                    for cap in scopes
                }
            else:
                progress = {}
                async with db_session() as read_db:
                    try:
                        if (
                            runtime and not queued_history
                            and not await (
                                maintenance
                                .claim_provider_dispatch
                            )(
                                read_db, scope, slot
                            )
                        ):
                            return None
                        for cap, item in scopes.items():
                            progress[
                                cap
                            ] = await (
                                maintenance
                                .load_or_initialize_provider_progress
                            )(
                                read_db,
                                item,
                                window_start=window_start,
                                window_end=window_end,
                            )
                        await read_db.commit()
                    except BaseException:
                        await read_db.rollback()
                        raise
            if (
                (qualify_attested_window or runtime)
                and receiver_hash is None
                and any(
                    (
                        state.last_completed_slot is not None
                        and (slot < state.last_completed_slot or (
                            slot == state.last_completed_slot
                            and not queued_history
                        ))
                    )
                    or (
                        account_state_snapshot_seqno is not None
                        and state.covered_until is not None
                        and window_end <= state.covered_until
                    )
                    for state in progress.values()
                )
            ):
                return None
            if runtime and any(
                state.window_end >= slot for state in progress.values()
            ):
                return None
            settlement_observations = None
            recent_tail = None
            # No work/financial database session held during network IO.
            async with opener(
                network=network, api_key=api_key, budget=budget
            ) as reader:
                if runtime and not queued_history:
                    recent_tail = await _settle_recent_provider_tail(
                        reader,
                        provider=provider,
                        network=network,
                        wallet=wallet,
                        masters=masters,
                        progress=progress,
                        window_start=window_start,
                        window_end=window_end,
                        limit=limit,
                        max_pages=max_pages,
                        budget=budget,
                    )
                result = await run_provider_pass(
                    reader,
                    provider=provider,
                    network=network,
                    wallet=wallet,
                    masters=masters,
                    progress=progress,
                    limit=limit,
                    max_pages=max_pages,
                    budget=budget,
                )
                if (
                    resolve_references
                    and not qualify_attested_window
                    and not runtime
                ):
                    settlement_references = (
                        await resolve_settlement_references(
                            reader,
                            result,
                            wallet=wallet,
                            masters=masters,
                            budget=budget,
                        )
                    )
                if (
                    collect_state_candidates
                    and not result.admission_closed
                    and set(result.scans) == set(scopes)
                    and all(
                        scan.exhausted for scan in result.scans.values()
                    )
                ):
                    try:
                        await collect_account_state_candidates(
                            reader,
                            result,
                            network=network,
                            wallet=wallet,
                            masters=masters,
                            budget=budget,
                            snapshot_seqno=account_state_snapshot_seqno,
                        )
                        await collect_provider_attested_windows(
                            reader,
                            result,
                            network=network,
                            wallet=wallet,
                            masters=masters,
                            progress=progress,
                            budget=budget,
                            max_transactions=min(
                                10000, limit * max_pages
                            ),
                        )
                    except Exception as exc:
                        result.account_state_candidates["error"] = {
                            "authenticated": False,
                            "reason": type(exc).__name__,
                        }
                if runtime:
                    settlement_references = (
                        await resolve_settlement_references(
                            reader,
                            result,
                            wallet=wallet,
                            masters=masters,
                            budget=budget,
                        )
                    )
                if qualify_attested_window and (
                    resolve_references
                    or settlement_references is not None
                ):
                    settlement_observations = (
                        attested_settlement_observations(
                            result, receiver_hash=receiver_hash
                        )
                    )
                    if (
                        receiver_hash is not None
                        and len(settlement_observations) != 1
                    ):
                        result.settlement_results = {"unresolved": 1}
                        return result
                    if resolve_references:
                        settlement_references = (
                            await resolve_settlement_references(
                                reader,
                                result,
                                wallet=wallet,
                                masters=masters,
                                budget=budget,
                                observations=settlement_observations,
                            )
                        )
                if qualification_anchors is not None:
                    await collect_isolated_window_evidence(
                        reader,
                        result,
                        network=network,
                        wallet=wallet,
                        masters=masters,
                        progress=progress,
                        anchors=qualification_anchors,
                        budget=budget,
                        max_transactions=min(10000, limit * max_pages),
                    )
            if settlement_references is not None:
                result.settlement_results = (
                    await settle_sdk_verified_observations(
                        result,
                        references=settlement_references,
                        session_factory=db_session,
                        require_resolved=resolve_references,
                        observations=settlement_observations,
                    )
                )
            if receiver_hash is not None:
                return result
            async with db_session() as audit_db:
                try:
                    await _annotate_sdk_historical_identity(
                        audit_db, result.observations
                    )
                    await _annotate_sdk_accounted_rows(
                        audit_db, result.observations, runtime=runtime
                    )
                    _annotate_sdk_linked_protocol_rows(result)
                    _annotate_sdk_empty_external_commands(
                        result, wallet=wallet
                    )
                    await _annotate_sdk_paid_outgoing(
                        audit_db,
                        result,
                        wallet=wallet,
                        master=masters["EFHC"],
                    )
                    _annotate_sdk_linked_outgoing_commands(
                        result, wallet=wallet
                    )
                    _annotate_sdk_provider_window_accounting(result)
                    completed = (
                        qualification_anchors is not None
                        or qualify_attested_window
                        or runtime
                    ) and await _stage_isolated_window_completion(
                        audit_db,
                        result,
                        scopes,
                        progress,
                        slot=slot,
                        attested_masters=masters
                        if qualify_attested_window or runtime
                        else None,
                        runtime=runtime,
                        **({'queued_history': True, 'target_end': window_end}
                           if queued_history else {}),
                    )
                    if not completed:
                        await _stage_sdk_qualification_progress(
                            audit_db,
                            result,
                            scopes,
                            progress,
                            runtime=runtime,
                            **({'queued_history': True}
                               if queued_history else {}),
                        )
                    diagnostic = result.diagnostic_payload(
                        slot=slot,
                        network=network,
                        wallet=wallet,
                        runtime=runtime,
                    )
                    if recent_tail is not None:
                        diagnostic["recent_tail"] = recent_tail
                    payload = json.dumps(
                        diagnostic,
                        ensure_ascii=False,
                        allow_nan=False,
                    )
                    await (
                        maintenance
                        .record_provider_candidate_diagnostic
                    )(
                        audit_db,
                        scope,
                        status="observed"
                        if (
                            completed and (
                                recent_tail is None
                                or recent_tail["status"] == "checked"
                            )
                            if runtime
                            else result.complete_scan
                        )
                        else "partial",
                        duration=int(budget.elapsed),
                        payload=payload,
                    )
                    await audit_db.commit()
                except BaseException:
                    await audit_db.rollback()
                    raise
        finally:
            await lock_db.rollback()
    if runtime and result.masterchain is not None and not result.errors:
        try:
            from app.integrations.ton_sdk_evidence import (
                masterchain_head_seqno,
            )
            from app.services.admin import (
                admin_ton_credentials_service as health,
            )

            masterchain_head_seqno(
                provider, result.masterchain, network="mainnet"
            )
            await health.record_working_provider_pass(provider, api_key)
        except Exception:
            logger.warning("TON provider health evidence unavailable")
    return result


async def run_scheduled_sdk_pass(provider, slot: int, budget):
    (
        'Run one of the two ordinary Scheduler phases with durable '
        'provider coverage.'
    )
    from app.domain.ton_provider_schedule import (
        PERIOD_SEC,
        PHASE_RESERVE_SEC,
    )

    cfg = get_settings()
    if not cfg.TON_MAIN_WALLET:
        return None
    end = slot - PHASE_RESERVE_SEC
    limit = min(1000, max(1, int(cfg.TON_WATCHER_POLL_LIMIT)))
    start = max(
        0, end - max(PERIOD_SEC, int(cfg.TON_RECONCILE_HOURS) * 3600)
    )
    if start >= end:
        return None
    return await run_sdk_candidate_pass(
        provider=provider,
        slot=slot,
        window_start=start,
        window_end=end,
        limit=limit,
        max_pages=min(100, max(1, 10_000 // limit)),
        budget=budget,
        runtime=True,
    )


async def run_queued_history_slice(
    provider, target_slot: int,
) -> tuple[bool, bool]:
    """One bounded slice of a fixed daily target. Never claim absent proof."""
    from app.core.database_core import db_session
    from app.domain.ton_provider_schedule import (
        PHASE_RESERVE_SEC, ProviderScope, VerificationSliceBudget,
        latest_due_slot,
    )
    from app.services import scheduler_maintenance_service as maintenance

    cfg = get_settings()
    if not cfg.TON_MAIN_WALLET:
        return False, False
    target_end = target_slot - PHASE_RESERVE_SEC
    current_slot = latest_due_slot(provider, int(_now_utc().timestamp()))
    if current_slot is None or current_slot < target_slot:
        return False, False
    scopes = {
        cap: ProviderScope(cfg.TON_NETWORK, provider, cfg.TON_MAIN_WALLET, cap)
        for cap in ("native", "jetton")
    }

    async def read_progress():
        async with db_session() as db:
            return {
                cap: (await maintenance.read_provider_progress(db, scope))[0]
                for cap, scope in scopes.items()
            }

    def complete(states):
        return all(
            state is not None and state.covered_until is not None
            and state.covered_until >= target_end
            for state in states.values()
        )

    old = await read_progress()
    if complete(old):
        return True, False
    start = max(0, target_end - 86400)
    limit = min(1000, max(1, int(cfg.TON_WATCHER_POLL_LIMIT)))
    await run_sdk_candidate_pass(
        provider=provider, slot=current_slot, window_start=start,
        window_end=target_end, limit=limit,
        max_pages=min(100, max(1, 10_000 // limit)),
        budget=VerificationSliceBudget.start(), runtime=True,
        queued_history=True,
    )
    new = await read_progress()
    return complete(new), new != old


async def _annotate_sdk_historical_identity(
    db: AsyncSession, observations: list[dict]
) -> None:
    (
        'Read-only alias/path audit, never an authorization to claim '
        'settlement.\n\n    A path can contain distinct transactions. '
        'Never use its notification hash\n    as a replacement '
        'financial identity just because it exists in history.\n    '
    )
    from app.integrations.ton_sdk_evidence import (
        historical_hash_candidates,
        historical_hash_diagnostic,
    )

    candidates = []
    all_aliases: set[str] = set()
    for item in observations:
        obs = item.get("observation")
        if obs is None:
            continue
        aliases = historical_hash_candidates(
            obs.source_hash, item.get("jetton_path")
        )
        all_aliases.update(aliases)
        candidates.append((item, aliases))
    found: list[tuple[str, str]] = []
    values = sorted(all_aliases)
    for offset in range(0, len(values), 256):
        rows = await crud.read_historical_ton_hashes(
            db, values[offset : offset + 256]
        )
        found.extend(
            (str(row[0]), str(row[1])) for row in rows.fetchall()
        )
    for item, aliases in candidates:
        item["historical_identity"] = historical_hash_diagnostic(
            aliases, found
        )


def _sdk_row_matches_accounted(
    item: dict, stored: dict, *, runtime: bool = False
) -> bool:
    (
        'Narrow read-through evidence; never authorization for a new '
        'payment.'
    )
    from app.integrations.ton_sdk_evidence import hash_bytes
    from app.integrations.ton_sdk_pagination import unsigned_int

    obs = item.get("observation")
    diag = item.get("historical_identity") or {}
    if obs is None or item.get("block_membership") is not True:
        return False
    if (
        diag.get("status")
        != "historical_key_found_requires_equivalence"
    ):
        return False
    matches = diag.get("matches", [])
    origins = {m.get("origin") for m in matches}
    terminal_inbox = runtime and stored.get("status") in {
        STATUS_PENDING_MANUAL,
        STATUS_EXPIRED_NO_CREDIT,
    }
    if origins != {"claim", "inbox"} and not (
        terminal_inbox and origins == {"inbox"}
    ):
        return False
    if {m.get("stored_tx_hash") for m in matches} != {
        stored.get("tx_hash")
    }:
        return False
    paid_statuses = {STATUS_CREDITED, STATUS_PAID_AUTO}
    if runtime:
        paid_statuses.add(STATUS_NFT_MANUAL)
    if not terminal_inbox and stored.get("status") not in paid_statuses:
        return False
    meta = stored.get("meta")
    if (
        not isinstance(meta, dict)
        or type(meta.get("transport_version")) is not int
        or meta["transport_version"] != 2
    ):
        return False
    try:
        when = trusted_datetime_from_unix(
            item.get("receiver_utime", obs.utime)
        )
        if (
            when is None
            or stored.get("trusted_operation_at") != when
            or (
                "claim" in origins
                and (
                    stored.get("claim_time") != when
                    or stored.get("claim_first_seen") is None
                    or stored.get("claim_owner") is None
                )
            )
            or canonicalize_ton_address(stored["from_address"])
            != obs.source
            or canonicalize_ton_address(stored["to_address"])
            != obs.destination
            or unsigned_int(meta.get("amount_atomic")) != obs.atomic
        ):
            return False
        stored_hash = hash_bytes(stored.get("tx_hash"))
        if stored_hash != obs.hash_binary:
            # Only a proven TON Center sender -> historical receiver
            # alias may
            # count an already committed row. Never choose a new
            # settlement key.
            path = item.get("jetton_path")
            proof = item.get("path_finality")
            if (
                item.get("capability") != "jetton"
                or obs.provider != "toncenter"
                or not isinstance(path, dict)
                or not isinstance(proof, dict)
                or hash_bytes(path.get("source_transaction"))
                != obs.hash_binary
                or hash_bytes(path.get("sender_tx")) != obs.hash_binary
                or hash_bytes(path.get("receiver_tx")) != stored_hash
                or path.get("internal_body_agreement") is not True
            ):
                return False
            hashes = {obs.hash_binary.hex(), stored_hash.hex()}
            notice = path.get("notification_tx")
            if notice is not None:
                hashes.add(hash_bytes(notice).hex())
                if path.get("notification_body_agreement") is not True:
                    return False
            if (
                len(hashes) != (3 if notice is not None else 2)
                or set(proof) != hashes
                or any(
                    type(v) is not int or v <= 0 for v in proof.values()
                )
            ):
                return False
        if item.get("capability") == "jetton":
            data = item.get("jetton_payload")
            asset = item.get("asset")
            if (
                not isinstance(data, dict)
                or asset not in {"EFHC", "USDT"}
                or data.get("payload_kind") not in {"text", "empty"}
                or data.get("atomic") != obs.atomic
                or data.get("sender") != obs.source
                or meta.get("asset") != "JETTON"
                or meta.get("financial_asset") != asset
                or meta.get("token_decimals")
                != {"EFHC": 8, "USDT": 6}[asset]
                or canonicalize_ton_address(meta["jetton_master"])
                != obs.master
            ):
                return False
            memo = data.get("memo")
            if memo is None and data["payload_kind"] != "empty":
                return False
        elif item.get("capability") == "native":
            if (
                item.get("native_payload_class")
                != "text_comment_candidate"
                or meta.get("asset") != "TON"
                or meta.get("financial_asset") != "TON"
                or meta.get("token_decimals") != 9
            ):
                return False
            memo = item.get("memo")
            if not isinstance(memo, str):
                return False
        else:
            return False
        return stored.get("memo") == (memo if memo is not None else "")
    except (
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OverflowError,
    ):
        return False


async def _annotate_sdk_accounted_rows(
    db: AsyncSession, observations: list[dict], *, runtime: bool = False
) -> None:
    (
        'Qualification readback from the existing financial contour '
        'only.'
    )
    keys: set[str] = set()
    for item in observations:
        diag = item.get("historical_identity") or {}
        if (
            diag.get("status")
            == "historical_key_found_requires_equivalence"
        ):
            keys.update(m["stored_tx_hash"] for m in diag["matches"])
    stored = {}
    values = sorted(keys)
    for offset in range(0, len(values), 256):
        result = await crud.read_accounted_ton_inbox(
            db, values[offset : offset + 256]
        )
        for row in result.mappings().all():
            stored[row["tx_hash"]] = dict(row)
    for item in observations:
        diag = item.get("historical_identity") or {}
        matches = diag.get("matches") or []
        key = matches[0]["stored_tx_hash"] if matches else None
        item.pop("accounted_without_claim", None)
        item["accounted_readback"] = bool(
            key in stored
            and _sdk_row_matches_accounted(
                item, stored[key], runtime=runtime
            )
        )
        if (
            runtime
            and item["accounted_readback"]
            and {m.get("origin") for m in matches} == {"inbox"}
        ):
            item["accounted_without_claim"] = True


def _annotate_sdk_linked_protocol_rows(result) -> None:
    (
        'Account for a proven native notification using its committed '
        'Jetton receiver.\n\n    The notification is not a separate '
        'deposit. The existing Inbox/global claim\n    is the durable '
        'reference; no new claim, ledger operation or coverage is '
        'made.\n    Require a unique complete incoming path and exact '
        'native-message agreement.\n    '
    )
    from app.integrations.ton_sdk_evidence import (
        _address,
        _message_body_agreement,
        hash_bytes,
    )

    linked: dict[str, list[dict[str, Any]]] = {}
    for item in result.observations:
        obs, path = item.get("observation"), item.get("jetton_path")
        if (
            item.get("capability") != "jetton"
            or obs is None
            or obs.provider != result.provider
            or not isinstance(path, dict)
            or path.get("notification_tx") is None
        ):
            continue
        try:
            notice = hash_bytes(path["notification_tx"]).hex()
        except (ValueError, TypeError):
            continue
        linked.setdefault(notice, []).append(item)
    for item in result.observations:
        if item.get("capability") != "native":
            continue
        item.pop("durable_disposition", None)
        if (
            item.get("nondeposit_class") != "jetton_protocol_value"
            or item.get("native_payload_class")
            != "jetton_protocol_value"
            or item.get("block_membership") is not True
        ):
            continue
        try:
            raw = item["raw"]
            notice = hash_bytes(raw["hash"]).hex()
            candidates = linked.get(notice, [])
            if len(candidates) != 1:
                continue
            jetton = candidates[0]
            obs, path = jetton["observation"], jetton["jetton_path"]
            if (
                jetton.get("accounted_readback") is not True
                or jetton.get("block_membership") is not True
                or jetton.get("transfer_direction") != "incoming"
                or path.get("internal_body_agreement") is not True
                or path.get("notification_body_agreement") is not True
            ):
                continue
            receiver = hash_bytes(path["receiver_tx"]).hex()
            sender = hash_bytes(path["sender_tx"]).hex()
            proof = jetton.get("path_finality")
            if (
                len({sender, receiver, notice}) != 3
                or not isinstance(proof, dict)
                or set(proof) != {sender, receiver, notice}
                or any(
                    type(v) is not int or v <= 0 for v in proof.values()
                )
                or item.get("path_finality") != {notice: proof[notice]}
            ):
                continue
            diag = jetton.get("historical_identity") or {}
            matches = diag.get("matches") or []
            origins = {m.get("origin") for m in matches}
            if (
                diag.get("status")
                != "historical_key_found_requires_equivalence"
                or (
                    origins != {"claim", "inbox"}
                    and not (
                        origins == {"inbox"}
                        and jetton.get("accounted_without_claim")
                        is True
                    )
                )
                or {
                    hash_bytes(m.get("stored_tx_hash")).hex()
                    for m in matches
                }
                != {receiver}
            ):
                continue
            msg = raw["in_msg"]
            witness = path["notification"]
            if (
                _address(raw["account"]) != obs.destination
                or _address(msg["destination"]) != obs.destination
                or _address(msg["source"])
                != _address(path["recipient_wallet"])
                or hash_bytes(msg["hash"]).hex()
                != hash_bytes(path["notification_message"]).hex()
                or hash_bytes(witness["hash"])
                != hash_bytes(msg["hash"])
                or not _message_body_agreement(
                    result.provider, msg, witness
                )
            ):
                continue
            item["durable_disposition"] = {
                "kind": "linked_jetton_notification",
                "notification_tx": notice,
                "committed_receiver_tx": receiver,
            }
        except (KeyError, ValueError, TypeError, AttributeError):
            continue


def _annotate_sdk_empty_external_commands(
    result, *, wallet: str
) -> None:
    (
        'Account for exact finalized zero-value commands with no '
        'outputs.\n\n    The existing audit transaction persists '
        'evidence and any cursor together.\n    An outgoing operation, '
        'ambiguous evidence or missing list stays unresolved.\n    '
        'This is not a payment, withdrawal settlement or complete '
        'coverage claim.\n    '
    )
    from app.integrations.ton_sdk_evidence import (
        external_command_outgoing_evidence,
        hash_bytes,
    )

    for item in result.observations:
        if (
            item.get("capability") != "native"
            or item.get("nondeposit_class")
            != "external_zero_value_command"
            or item.get("block_membership") is not True
            or item.get("transfer_direction") is not None
            or item.get("outgoing_evidence_error") is not None
            or item.get("outgoing_messages") != []
        ):
            continue
        try:
            row = item["raw"]
            identity = hash_bytes(row["hash"]).hex()
            seqno = item["masterchain_seqno"]
            if type(seqno) is not int or seqno <= 0:
                continue
            if external_command_outgoing_evidence(
                result.provider,
                row,
                item["exact_external_command"],
                account=wallet,
            ):
                continue
            item["durable_disposition"] = {
                "kind": "external_zero_value_no_outputs",
                "tx_hash": identity,
                "masterchain_seqno": seqno,
            }
        except (KeyError, ValueError, TypeError, AttributeError):
            continue


def _sdk_native_disposition_identity(item: dict) -> str | None:
    (
        'Bind a previously annotated nonfinancial disposition to its '
        'exact row.'
    )
    from app.integrations.ton_sdk_evidence import hash_bytes

    disposition = item.get("durable_disposition")
    if (
        item.get("capability") != "native"
        or item.get("block_membership") is not True
        or not isinstance(disposition, dict)
    ):
        return None
    try:
        identity = hash_bytes(item["raw"]["hash"]).hex()
        if (
            item.get("nondeposit_class") == "jetton_protocol_value"
            and disposition.get("kind") == "linked_jetton_notification"
            and hash_bytes(disposition["notification_tx"]).hex()
            == identity
            and hash_bytes(disposition["committed_receiver_tx"]).hex()
            != identity
        ):
            return identity
        if (
            item.get("nondeposit_class")
            == "external_zero_value_command"
            and disposition.get("kind")
            in {
                "external_zero_value_no_outputs",
                "linked_paid_outgoing_command",
            }
            and hash_bytes(disposition["tx_hash"]).hex() == identity
            and type(disposition.get("masterchain_seqno")) is int
            and disposition["masterchain_seqno"] > 0
            and disposition["masterchain_seqno"]
            == item.get("masterchain_seqno")
        ):
            if disposition["kind"] == "linked_paid_outgoing_command":
                links = disposition["sender_txs"]
                if (
                    not isinstance(links, list)
                    or not links
                    or len({hash_bytes(h) for h in links}) != len(links)
                    or hash_bytes(identity)
                    in {hash_bytes(h) for h in links}
                    or len(links) != len(item["outgoing_messages"])
                ):
                    return None
            return identity
    except (KeyError, ValueError, TypeError, AttributeError):
        pass
    return None


async def _annotate_sdk_paid_outgoing(
    db, result, *, wallet: str, master: str
) -> None:
    (
        'Recognize only an already committed EFHC withdrawal with '
        'exact receiver identity.'
    )
    from app.integrations.ton_sdk_evidence import (
        hash_bytes,
        historical_hash_candidates,
        jetton_observation,
        jetton_payload_evidence,
    )

    wallet, master = (
        canonicalize_ton_address(wallet),
        canonicalize_ton_address(master),
    )
    accepted: dict[int, tuple[dict[str, Any], str, str]] = {}
    conflicts: set[int] = set()
    for item in result.observations:
        if (
            item.get("capability") != "jetton"
            or item.get("transfer_direction") != "outgoing"
            or item.get("asset") != "EFHC"
            or item.get("block_membership") is not True
        ):
            continue
        try:
            obs = jetton_observation(result.provider, item["raw"])
            path, proof = item["jetton_path"], item["path_finality"]
            sender, receiver = (
                hash_bytes(path[k]).hex()
                for k in ("sender_tx", "receiver_tx")
            )
            notice = path.get("notification_tx")
            hashes = {sender, receiver} | (
                {hash_bytes(notice).hex()}
                if notice is not None
                else set()
            )
            if (
                obs.source != wallet
                or obs.destination == wallet
                or obs.master != master
                or obs.hash_binary.hex() not in (sender, receiver)
                or hash_bytes(path["source_transaction"])
                != obs.hash_binary
                or len(hashes) != (3 if notice is not None else 2)
                or set(proof) != hashes
                or any(
                    type(n) is not int or n <= 0 for n in proof.values()
                )
                or jetton_payload_evidence(
                    result.provider, item["raw"], path
                )
                != item.get("jetton_payload")
            ):
                continue
            aliases = historical_hash_candidates(receiver)
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
        rows = (
            (
                await crud.read_sdk_withdrawal_evidence(
                    db, sorted(aliases)
                )
            )
            .mappings()
            .all()
        )
        if len(rows) != 1:
            continue
        row = rows[0]
        try:
            if (
                hash_bytes(row["tx_hash"]).hex() != receiver
                or row["status"] != "PAID"
                or row["hold_done"] is not True
                or row["refund_done"] is not False
                or row["processed_at"] is None
                or type(row["id"]) is not int
                or row["id"] <= 0
                or canonicalize_ton_address(row["external_address"])
                != obs.destination
                or row["amount"] != Decimal(obs.atomic).scaleb(-8)
            ):
                continue
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
        key = row["id"]
        if key in accepted or key in conflicts:
            conflicts.add(key)
            accepted.pop(key, None)
            continue
        accepted[key] = (item, sender, receiver)
    senders = [sender for _, sender, _ in accepted.values()]
    receivers = [receiver for _, _, receiver in accepted.values()]
    for key, (item, sender, receiver) in accepted.items():
        if senders.count(sender) != 1 or receivers.count(receiver) != 1:
            continue
        item["durable_disposition"] = {
            "kind": "paid_efhc_withdrawal",
            "sender_tx": sender,
            "receiver_tx": receiver,
            "withdrawal_id": key,
        }


def _sdk_outgoing_disposition_identity(item: dict) -> str | None:
    from app.integrations.ton_sdk_evidence import hash_bytes

    marker = item.get("durable_disposition")
    if (
        item.get("capability") != "jetton"
        or item.get("asset") != "EFHC"
        or item.get("transfer_direction") != "outgoing"
        or item.get("block_membership") is not True
        or not isinstance(marker, dict)
        or marker.get("kind") != "paid_efhc_withdrawal"
    ):
        return None
    try:
        path = item["jetton_path"]
        sender, receiver = (
            hash_bytes(path[k]).hex()
            for k in ("sender_tx", "receiver_tx")
        )
        if (
            sender != receiver
            and hash_bytes(marker["sender_tx"]).hex() == sender
            and hash_bytes(marker["receiver_tx"]).hex() == receiver
            and type(marker["withdrawal_id"]) is int
            and marker["withdrawal_id"] > 0
        ):
            return sender
    except (KeyError, ValueError, TypeError, AttributeError):
        pass
    return None


def _annotate_sdk_linked_outgoing_commands(
    result, *, wallet: str
) -> None:
    (
        'Account native command gas only when every output links to a '
        'paid EFHC sender.'
    )
    from app.integrations.ton_sdk_evidence import (
        _address,
        _message_body_agreement,
        _opcode,
        _successful_jetton_tx,
        external_command_outgoing_evidence,
        hash_bytes,
    )
    from app.integrations.ton_sdk_pagination import unsigned_int

    wallet = canonicalize_ton_address(wallet)
    linked: dict[str, tuple[str, dict[str, Any]] | None] = {}
    for item in result.observations:
        sender = _sdk_outgoing_disposition_identity(item)
        if sender is None:
            continue
        try:
            tx = item["outgoing_sender_tx"]
            message = tx["in_msg"]
            if (
                hash_bytes(tx["hash"]).hex() != sender
                or _address(tx["account"])
                != _address(item["jetton_path"]["sender_wallet"])
                or _address(message["destination"])
                != _address(tx["account"])
                or _address(message["source"]) != wallet
                or message.get("bounced") is not False
                or _opcode(result.provider, message) != 0x0F8A7EA5
            ):
                continue
            _successful_jetton_tx(result.provider, tx)
            key = hash_bytes(message["hash"]).hex()
            linked[key] = (
                (sender, message) if key not in linked else None
            )
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    for item in result.observations:
        if (
            item.get("capability") != "native"
            or item.get("nondeposit_class")
            != "external_zero_value_command"
            or item.get("transfer_direction") != "outgoing"
            or item.get("block_membership") is not True
            or item.get("outgoing_evidence_error") is not None
        ):
            continue
        try:
            raw, exact = item["raw"], item["exact_external_command"]
            seqno = item["masterchain_seqno"]
            if type(seqno) is not int or seqno <= 0:
                continue
            verified = external_command_outgoing_evidence(
                result.provider, raw, exact, account=wallet
            )
            if not verified or list(verified) != item.get(
                "outgoing_messages"
            ):
                continue
            exact_row = (
                exact
                if result.provider == "tonapi"
                else exact["transactions"][0]
            )
            raw_messages = {
                hash_bytes(m["hash"]).hex(): m for m in raw["out_msgs"]
            }
            exact_messages = {
                hash_bytes(m["hash"]).hex(): m
                for m in exact_row["out_msgs"]
            }
            senders = []
            for msg in verified:
                key = msg["message_hash"]
                link = linked.get(key)
                if link is None:
                    raise ValueError(
                        "missing or ambiguous outgoing command link"
                    )
                sender, inbound = link
                if (
                    _address(inbound["destination"])
                    != msg["destination"]
                    or unsigned_int(inbound["value"]) != msg["atomic"]
                    or unsigned_int(inbound["created_lt"])
                    != msg["created_lt"]
                    or not _message_body_agreement(
                        result.provider, raw_messages[key], inbound
                    )
                    or not _message_body_agreement(
                        result.provider, exact_messages[key], inbound
                    )
                ):
                    raise ValueError("outgoing command link conflict")
                senders.append(sender)
            if len(set(senders)) != len(verified):
                continue
            item["durable_disposition"] = {
                "kind": "linked_paid_outgoing_command",
                "tx_hash": hash_bytes(raw["hash"]).hex(),
                "masterchain_seqno": seqno,
                "sender_txs": senders,
            }
        except (KeyError, ValueError, TypeError, AttributeError):
            continue


def _sdk_row_has_durable_disposition(item: dict) -> bool:
    return (
        item.get("accounted_readback") is True
        or _sdk_native_disposition_identity(item) is not None
        or _sdk_outgoing_disposition_identity(item) is not None
    )


def _annotate_sdk_provider_window_accounting(result) -> None:
    (
        'Record existing committed dispositions for each compared '
        'provider window.'
    )
    for evidence in result.provider_attested_windows.values():
        try:
            evidence["accounting"] = _sdk_window_accounting_diagnostic(
                provider=result.provider,
                capability=evidence["capability"],
                account=evidence["account"],
                matched=evidence["matched"],
                unresolved=evidence["unresolved"],
                observations=result.observations
                if evidence["matched"]
                else (),
            )
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            evidence["accounting_error"] = type(exc).__name__


def _sdk_window_accounting_diagnostic(
    *, provider, capability, account, matched, unresolved, observations
):
    (
        'Bind chain comparisons to committed readback, not to a new '
        'watermark.\n\n    Only call after chain/index comparison and '
        '_annotate_sdk_accounted_rows.\n    Unknown, nonfinancial, '
        'outgoing and unmatched rows stay unresolved until\n    an '
        'explicit durable disposition is proven. No financial write or '
        'CAS.\n    '
    )
    from app.integrations.ton_sdk_evidence import _address, hash_bytes

    if provider not in ("tonapi", "toncenter") or capability not in (
        "native",
        "jetton",
    ):
        raise ValueError("invalid diagnostic scope")
    account = canonicalize_ton_address(account)

    def canonical(keys):
        result = tuple(hash_bytes(key).hex() for key in keys)
        if len(result) != len(set(result)):
            raise ValueError("duplicate chain identity")
        return result

    matched, unresolved = canonical(matched), canonical(unresolved)
    if set(matched) & set(unresolved):
        raise ValueError("overlapping chain identities")
    wanted = set(matched)
    readbacks = {}
    for item in observations:
        obs = item.get("observation")
        if item.get("capability") != capability:
            continue
        if obs is not None and obs.provider != provider:
            raise ValueError("foreign provider observation")
        disposition_key = _sdk_native_disposition_identity(item)
        if capability == "native" and disposition_key is not None:
            if _address(item["raw"]["account"]) != account:
                continue
            key = disposition_key
        elif (
            capability == "jetton"
            and _sdk_outgoing_disposition_identity(item) is not None
        ):
            if (
                canonicalize_ton_address(
                    item["jetton_path"]["sender_wallet"]
                )
                != account
            ):
                continue
            key = _sdk_outgoing_disposition_identity(item)
        elif obs is None:
            continue
        elif capability == "jetton":
            path = item.get("jetton_path")
            if (
                not isinstance(path, dict)
                or canonicalize_ton_address(path["recipient_wallet"])
                != account
            ):
                continue
            key = hash_bytes(path.get("receiver_tx")).hex()
        else:
            if canonicalize_ton_address(obs.destination) != account:
                continue
            key = obs.hash_binary.hex()
        if key not in wanted:
            continue
        if key in readbacks:
            raise ValueError("ambiguous accounting observation")
        readbacks[key] = item
    accounted = []
    stored_keys = set()
    for key in matched:
        item = readbacks.get(key, {})
        if (
            capability == "native"
            and _sdk_native_disposition_identity(item) == key
        ):
            accounted.append(key)
            continue
        if (
            capability == "jetton"
            and _sdk_outgoing_disposition_identity(item) == key
        ):
            accounted.append(key)
            continue
        diag = item.get("historical_identity") or {}
        matches = diag.get("matches") or []
        origins = {m.get("origin") for m in matches}
        if (
            item.get("accounted_readback") is not True
            or item.get("block_membership") is not True
            or diag.get("status")
            != "historical_key_found_requires_equivalence"
            or (
                origins != {"claim", "inbox"}
                and not (
                    origins == {"inbox"}
                    and item.get("accounted_without_claim") is True
                )
            )
        ):
            continue
        identities = {
            hash_bytes(m.get("stored_tx_hash")).hex() for m in matches
        }
        if (
            len(identities) != 1
            or key not in identities
            or identities & stored_keys
        ):
            raise ValueError("ambiguous committed receiver identity")
        stored_keys.update(identities)
        accounted.append(key)
    return {
        "accounted": tuple(accounted),
        "unresolved": tuple(k for k in matched if k not in accounted)
        + unresolved,
        "coverage_proven": False,
    }


def _sdk_accounted_continuation(
    result, scope, progress, *, runtime: bool = False
):
    (
        'Candidate CAS transition only; no coverage or completed slot '
        'advance.'
    )
    errors = set(result.errors) - (
        {"wallet:USDT"} if runtime else set()
    )
    if (
        result.provider != scope.provider
        or result.admission_closed
        or errors
    ):
        return None
    scan = result.scans.get(scope.capability)
    if scan is None:
        return None
    advancing = (
        scan.reason == "page_budget"
        and not scan.exhausted
        and bool(scan.records)
        and scan.next_before_lt is not None
    )
    replaying = (
        scan.exhausted
        and scan.reason == "end_of_history"
        and scan.next_before_lt is None
        and progress.before_lt is not None
    )
    if not (advancing or replaying):
        return None
    items = [
        i
        for i in result.observations
        if i.get("capability") == scope.capability
    ]
    if len(items) != len(scan.records) or any(
        i.get("raw") != row or not _sdk_row_has_durable_disposition(i)
        for i, row in zip(items, scan.records, strict=False)
    ):
        return None
    if replaying:
        return progress.replay_uncovered(scope)
    return progress.resume(scope, before_lt=scan.next_before_lt)


async def _stage_isolated_window_completion(
    db,
    result,
    scopes,
    progress,
    *,
    slot: int,
    attested_masters: dict[str, str] | None = None,
    runtime: bool = False,
    queued_history: bool = False,
    target_end: int = 0,
) -> bool:
    (
        'Atomically complete both scopes from a fully accounted '
        'window.\n\n    All native and both Jetton wallet rows must be '
        'accounted, including the\n    entire owner history. A '
        'provider-verified zero proves the empty USDT scope.\n    '
    )
    from app.domain.ton_provider_schedule import (
        PERIOD_SEC,
        PHASE_RESERVE_SEC,
    )
    from app.integrations.ton_sdk_provider_pass import (
        _provider_attested_usdt_zero,
    )
    from app.services import (
        scheduler_maintenance_service as maintenance,
    )

    if runtime and attested_masters is None:
        raise ValueError(
            "runtime coverage requires provider-attested windows"
        )
    if not runtime and get_settings().ENV != "ci":
        raise RuntimeError(
            "isolated coverage qualification requires CI"
        )
    attested = attested_masters is not None
    windows = (
        result.provider_attested_windows
        if attested
        else result.isolated_windows
    )
    if (
        set(windows) != {"native", "EFHC", "USDT"}
        or set(scopes) != {"native", "jetton"}
        or set(progress) != set(scopes)
        or set(result.scans) != set(scopes)
    ):
        return False
    native = scopes["native"]
    if any(
        (scope.provider, scope.network, scope.wallet, scope.capability)
        != (result.provider, native.network, native.wallet, cap)
        for cap, scope in scopes.items()
    ):
        return False
    zero = None
    if not result.complete_scan:
        if attested_masters is None:
            return False
        zero = _provider_attested_usdt_zero(
            result,
            network=native.network,
            wallet=native.wallet,
            masters=attested_masters,
            progress=progress,
        )
        if (
            zero is None
            or windows["USDT"].get("zero_operation_evidence") != zero
        ):
            return False
    for cap in scopes:
        state = progress[cap]
        scan = result.scans[cap]
        items = [
            i for i in result.observations if i.get("capability") == cap
        ]
        if (
            state.before_lt is not None
            or scan.reason != "end_of_history"
            or scan.next_before_lt is not None
            or len(items) != len(scan.records)
            or any(
                i.get("raw") != row
                or not _sdk_row_has_durable_disposition(i)
                for i, row in zip(items, scan.records, strict=False)
            )
        ):
            return False
    for asset, evidence in windows.items():
        cap = "native" if asset == "native" else "jetton"
        scope, state = scopes[cap], progress[cap]
        if (
            evidence["capability"] != cap
            or evidence["provider"] != scope.provider
            or evidence["window_start"] != state.window_start
            or evidence["window_end"] != state.window_end
            or (cap == "native" and evidence["account"] != scope.wallet)
        ):
            return False
        if attested:
            if asset == "USDT" and zero is not None:
                if (
                    evidence["account"] != zero["account"]
                    or evidence["matched"]
                    or evidence["unresolved"]
                ):
                    return False
            elif (
                "provider_attested_anchor" not in evidence
                or "zero_operation_evidence" in evidence
            ):
                return False
            outcome = evidence.get("accounting")
            if (
                not outcome
                or "accounting_error" in evidence
                or tuple(outcome["accounted"])
                != tuple(evidence["matched"])
            ):
                return False
        else:
            outcome = _sdk_window_accounting_diagnostic(
                provider=scope.provider,
                capability=cap,
                account=evidence["account"],
                matched=evidence["matched"],
                unresolved=evidence["unresolved"],
                observations=result.observations,
            )
            evidence["accounting"] = outcome
        if outcome["unresolved"]:
            return False
    # Both CAS updates and the existing diagnostic share the caller's
    # audit
    # transaction. A second-scope conflict rolls back the first as well.
    if runtime:
        candidates = {
            cap: progress[cap].complete_window(
                scope,
                slot=slot,
                next_window_end=(
                    progress[cap].queued_next_window_end(target_end)
                    if queued_history else max(
                        progress[cap].window_end + PERIOD_SEC,
                        slot - PHASE_RESERVE_SEC,
                    )
                ),
                queued_slice=queued_history,
            )
            for cap, scope in scopes.items()
        }
        save_completion = maintenance.stage_provider_window_completion
    else:
        candidates = {
            cap: progress[cap].complete_isolated_window(
                scope, slot=slot
            )
            for cap, scope in scopes.items()
        }
        save_completion = maintenance.stage_isolated_provider_completion
    transitions = {}
    for cap, scope in scopes.items():
        old, candidate = progress[cap], candidates[cap]
        if not await save_completion(
            db,
            scope,
            expected=old.encode(scope),
            progress=candidate,
            slot=slot,
            **({'queued_slice': True, 'target_end': target_end}
               if queued_history else {}),
        ):
            raise RuntimeError(
                "provider coverage CAS conflict"
                if runtime
                else "isolated coverage CAS conflict"
            )
        transitions[cap] = {
            "kind": (
                "provider_attested_window_complete"
                if runtime
                else "isolated_attested_window_complete"
                if attested
                else "isolated_fixture_window_complete"
            ),
            "from_revision": old.revision,
            "to_revision": candidate.revision,
            "covered_until": candidate.covered_until,
            "last_completed_slot": candidate.last_completed_slot,
            "coverage_proven": runtime,
        }
    result.progress_transitions.update(transitions)
    return True


async def _stage_sdk_qualification_progress(
    db: AsyncSession, result, scopes, progress, *, runtime: bool = False,
    queued_history: bool = False,
) -> None:
    (
        'Stage both scoped transitions together with existing '
        'diagnostics.\n\n    A CAS conflict aborts its transaction; '
        "neither provider's uncovered range\n    can be silently "
        'replaced or marked covered. The caller commits or rolls\n    '
        'back both progress and diagnostics; no new settlement is '
        'performed.\n    '
    )
    if runtime and (
        any(
            scan.reason in {"page_budget", "boundary_saturated"}
            for scan in result.scans.values()
        )
        or result.errors.get("historical_zero:USDT")
        == "window_block_budget"
        or (queued_history and result.admission_closed
            and set(result.scans) == set(scopes)
            and all(scan.exhausted for scan in result.scans.values()))
    ):
        from app.services import (
            scheduler_maintenance_service as maintenance,
        )

        narrower = {
            cap: progress[cap].narrow_uncovered_window(scope)
            for cap, scope in scopes.items()
        }
        if all(
            candidate is not None for candidate in narrower.values()
        ):
            for cap, scope in scopes.items():
                old, candidate = progress[cap], narrower[cap]
                if not await maintenance.stage_narrow_provider_window(
                    db,
                    scope,
                    expected=old.encode(scope),
                    progress=candidate,
                ):
                    raise RuntimeError(
                        "narrowed provider window CAS conflict"
                    )
            result.progress_transitions.update(
                {
                    cap: {
                        "kind": "narrow_uncovered_window",
                        "window_end": candidate.window_end,
                        "coverage_proven": False,
                    }
                    for cap, candidate in narrower.items()
                }
            )
            return
    for cap, scope in scopes.items():
        old = progress[cap]
        candidate = _sdk_accounted_continuation(
            result, scope, old, runtime=runtime
        )
        if candidate is None:
            continue
        if not await _stage_sdk_accounted_continuation(
            db, result, scope, old, runtime=runtime
        ):
            raise RuntimeError(
                "accounted provider progress CAS conflict"
            )
        result.progress_transitions[cap] = {
            "from_revision": old.revision,
            "to_revision": candidate.revision,
            "before_lt": candidate.before_lt,
            "kind": "replay_uncovered"
            if candidate.before_lt is None
            else "accounted_cursor",
            "coverage_proven": False,
        }


async def _stage_sdk_accounted_continuation(
    db: AsyncSession, result, scope, progress, *, runtime: bool = False
) -> bool:
    (
        'Qualification CAS; caller owns commit/rollback, no money '
        'mutation.'
    )
    from app.services import (
        scheduler_maintenance_service as maintenance,
    )

    candidate = _sdk_accounted_continuation(
        result, scope, progress, runtime=runtime
    )
    if candidate is None:
        return False
    return await maintenance.stage_provider_continuation(
        db, scope, expected=progress.encode(scope), progress=candidate
    )


def _sdk_verified_incoming(
    item: dict, *, legacy_reference: TonAPIEvent
) -> IncomingTx:
    (
        'Qualification bridge to the existing DTO with an '
        'independently resolved\n    legacy reference. Neither an '
        'absent historical key nor a trace path\n    authorizes '
        'choosing a new settlement identity. Different transaction\n   '
        ' identities, even within one trace, remain blocked.\n    '
    )
    from app.integrations.ton_sdk_evidence import (
        NativeObservation,
        TransferObservation,
        hash_bytes,
    )

    obs = item.get("observation")
    if item.get("block_membership") is not True or not isinstance(
        obs, (NativeObservation, TransferObservation)
    ):
        raise ValueError("SDK observation has no positive membership")
    legacy_identity = hash_bytes(legacy_reference.tx_hash)
    operation_utime = (
        item.get("receiver_utime", obs.utime)
        if isinstance(obs, TransferObservation)
        else obs.utime
    )
    if (
        canonicalize_ton_address(legacy_reference.from_address)
        != obs.source
        or canonicalize_ton_address(legacy_reference.to_address)
        != obs.destination
        or type(legacy_reference.utime) is not int
        or legacy_reference.utime != operation_utime
    ):
        raise ValueError("SDK/legacy identity conflict")
    proof = item.get("path_finality")
    hashes = {obs.hash_binary.hex()}
    if isinstance(obs, TransferObservation):
        path, payload = (
            item.get("jetton_path"),
            item.get("jetton_payload"),
        )
        if not isinstance(path, dict) or not isinstance(payload, dict):
            raise ValueError("missing Jetton path or TL-B evidence")
        sender = hash_bytes(path.get("sender_tx"))
        receiver = hash_bytes(path.get("receiver_tx"))
        notice = (
            hash_bytes(path["notification_tx"])
            if path.get("notification_tx") is not None
            else None
        )
        if (
            sender == receiver
            or notice in {sender, receiver}
            or hash_bytes(path.get("source_transaction"))
            != obs.hash_binary
            or obs.hash_binary not in {sender, receiver, notice}
            or path.get("internal_body_agreement") is not True
            or (
                notice is not None
                and path.get("notification_body_agreement") is not True
            )
        ):
            raise ValueError("SDK Jetton path identity conflict")
        # Only the previously qualified TON Center sender -> legacy
        # receiver
        # equivalence is allowed across distinct transaction hashes.
        # Do not infer a new key from the path or rekey existing
        # records.
        if legacy_identity != obs.hash_binary and not (
            obs.provider == "toncenter"
            and obs.hash_binary == sender
            and legacy_identity == receiver
        ):
            raise ValueError("SDK/legacy identity conflict")
        hashes.update((sender.hex(), receiver.hex()))
        if notice is not None:
            hashes.add(notice.hex())
        if (
            item.get("asset") not in {"EFHC", "USDT"}
            or payload.get("atomic") != obs.atomic
            or payload.get("sender") != obs.source
            or payload.get("payload_kind") not in {"text", "empty"}
            or legacy_reference.asset != "JETTON"
            or canonicalize_ton_address(legacy_reference.jetton_master)
            != obs.master
            or legacy_reference.amount != Decimal(0)
            or legacy_reference.amount_asset != Decimal(obs.atomic)
        ):
            raise ValueError("SDK/legacy Jetton transport conflict")
        memo = payload.get("memo")
        if (
            payload["payload_kind"] == "empty"
            and memo is not None
            or payload["payload_kind"] == "text"
            and not isinstance(memo, str)
        ):
            raise ValueError("unknown Jetton MEMO")
        tx = IncomingTx(
            legacy_reference.tx_hash,
            obs.source,
            obs.destination,
            Decimal(0),
            memo if memo is not None else "",
            operation_utime,
            "JETTON",
            obs.master,
            Decimal(obs.atomic),
        )
    else:
        if legacy_identity != obs.hash_binary:
            raise ValueError("SDK/legacy identity conflict")
        memo = item.get("memo")
        amount = external_amount_from_display(
            "TON", Decimal(obs.atomic).scaleb(-9)
        )
        if (
            item.get("native_payload_class") != "text_comment_candidate"
            or not isinstance(memo, str)
            or legacy_reference.asset != "TON"
            or legacy_reference.amount != amount.display
        ):
            raise ValueError("SDK/legacy native transport conflict")
        tx = IncomingTx(
            legacy_reference.tx_hash,
            obs.source,
            obs.destination,
            amount.display,
            memo,
            obs.utime,
        )
    if (
        not isinstance(proof, dict)
        or set(proof) != hashes
        or any(type(v) is not int or v <= 0 for v in proof.values())
        or tx.memo != legacy_reference.memo
    ):
        raise ValueError("SDK/legacy finality or MEMO conflict")
    return tx


class SDKSettlementIdentityConflict(ValueError):
    (
        'A conflicting stored settlement identity must remain '
        'unresolved.'
    )


async def _process_sdk_qualification_tx(
    db: AsyncSession, item: dict, *, legacy_reference: TonAPIEvent
) -> str:
    (
        'Use the canonical Watcher behind the shared SDK settlement '
        'lock.\n\n    Serialize the proven binary receiver/native '
        'identity across candidates, re-read\n    historical aliases '
        'after the lock, then use the sole existing Watcher.\n    '
        'Existing process_incoming_tx retains its own commit behavior. '
        'The caller\n    rolls back on failure; a successful commit is '
        're-read independently.\n    '
    )
    from hashlib import sha256

    from app.integrations.ton_sdk_evidence import (
        hash_bytes,
        historical_hash_candidates,
    )

    tx = _sdk_verified_incoming(item, legacy_reference=legacy_reference)
    # The serialized identity is the proven receiver transaction for
    # Jetton,
    # not a provider-specific sender hash or the textual encoding of a
    # hash.
    # Keep the exact legacy settlement key for the sole financial
    # writer.
    path = item.get("jetton_path") if tx.asset == "JETTON" else None
    identity = hash_bytes(
        path["receiver_tx"] if path is not None else tx.tx_hash
    )
    digest = sha256(b"efhc.ton.watcher.settlement:" + identity).digest()
    keys = (
        int.from_bytes(digest[:4], "big", signed=True),
        int.from_bytes(digest[4:8], "big", signed=True),
    )
    await crud.lock_sdk_watcher_transaction(db, keys)
    aliases = historical_hash_candidates(
        tx.tx_hash, item.get("jetton_path")
    )
    found = await crud.read_historical_ton_hashes(db, sorted(aliases))
    historical = {str(row[1]) for row in found.fetchall()}
    if historical:
        if len(historical) != 1 or any(
            hash_bytes(key) != hash_bytes(tx.tx_hash)
            for key in historical
        ):
            raise SDKSettlementIdentityConflict(
                "ambiguous historical settlement key"
            )
        # Reuse the exact historical encoding for the same binary
        # identity.
        # Do not rewrite the persisted key or adopt a different path
        # transaction.
        tx.tx_hash = next(iter(historical))
    return await process_incoming_tx(db, tx)


async def settle_sdk_verified_observations(
    result,
    *,
    references,
    session_factory,
    require_resolved: bool = False,
    observations: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    (
        'Execute independently matched SDK observations using the sole '
        'Watcher.\n\n    The explicit qualification caller owns '
        'database isolation and supplies\n    independently resolved '
        'legacy-compatible references. Never manufacture a\n    '
        'reference from the observation being qualified. A missing '
        'reference leaves\n    an event unresolved. Each financial '
        'event has its own transaction boundary;\n    the existing '
        'writer, identity lock, time barriers and Bank/Ledger are '
        'reused.\n    '
    )
    from app.integrations.ton_sdk_evidence import hash_bytes

    indexed: dict[bytes, list[TonAPIEvent]] = {}
    for reference in references:
        identity = hash_bytes(reference.tx_hash)
        indexed.setdefault(identity, []).append(reference)

    stats: dict[str, int] = {}
    for item in (
        result.observations if observations is None else observations
    ):
        obs = item.get("observation")
        if (
            obs is None
            or obs.provider != result.provider
            or item.get("block_membership") is not True
            or item.get("nondeposit_class") is not None
            or item.get("transfer_direction")
            in {"outgoing", "self_transfer"}
        ):
            continue
        if (
            require_resolved
            and item.get("reference_resolution") != "resolved"
        ):
            stats["unresolved"] = stats.get("unresolved", 0) + 1
            continue
        keys = {obs.hash_binary}
        path = item.get("jetton_path")
        if isinstance(path, dict):
            try:
                keys.add(hash_bytes(path["receiver_tx"]))
            except (KeyError, ValueError, TypeError):
                stats["unresolved"] = stats.get("unresolved", 0) + 1
                continue
        compatible = []
        for key in keys:
            for reference in indexed.get(key, []):
                try:
                    _sdk_verified_incoming(
                        item, legacy_reference=reference
                    )
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    AttributeError,
                ):
                    continue
                compatible.append(reference)
        if len(compatible) != 1:
            stats["unresolved"] = stats.get("unresolved", 0) + 1
            continue
        async with session_factory() as db:
            try:
                outcome = await _process_sdk_qualification_tx(
                    db,
                    item,
                    legacy_reference=compatible[0],
                )
                await db.commit()
            except SDKSettlementIdentityConflict:
                await db.rollback()
                outcome = "unresolved"
            except BaseException:
                await db.rollback()
                raise
        stats[outcome] = stats.get(outcome, 0) + 1
    return stats
