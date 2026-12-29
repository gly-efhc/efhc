from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from app.identity.api_contract import PydanticGlobalId
from app.schemas.id_schemas import ApiLifetimeId
from pydantic import BaseModel, Field


class AdminTransferIn(BaseModel):
    global_id: PydanticGlobalId = Field(
        ...,
        description=(
            "Канонический global_id пользователя: десять ASCII-цифр"
        ),
    )
    direction: str = Field(
        ...,
        description="Направление перевода (credit|debit)",
        pattern=r"^(credit|debit)$",
    )
    balance: str = Field(
        "main",
        description="Баланс (main|bonus)",
        pattern=r"^(main|bonus)$",
    )
    amount: Decimal = Field(..., description="Сумма EFHC (>= 0)")
    reason: str | None = Field(
        None,
        description="Причина/комментарий (логируется)",
        max_length=255,
    )


class AdminAccessOut(BaseModel):
    """Server-side подтверждение доступа к админ-панели."""

    global_id: PydanticGlobalId
    role: str
    access_method: str
    access_method_label: str


class AdminTransferOut(BaseModel):
    ok: bool
    global_id: str
    balance: str
    direction: str
    amount: str
    bank_balance_after: str | None = None
    user__main__after: str | None = None
    user_bonus_after: str | None = None
    idempotency_key: str
    reused: bool = False


class TonReconcileIn(BaseModel):
    """Режимы реконсиляции входящих TON."""

    since_utime: int | None = None
    last_hours: int | None = 6
    limit: int = 1000


class TonReconcileOut(BaseModel):
    ok: bool
    processed: int
    parsed: int
    credited: int
    duplicates: int
    errors: int
    diagnostics: dict[str, int] = Field(default_factory=dict)
    note: str | None = None


class ReportsOverviewOut(BaseModel):
    ok: bool
    ts: datetime
    counters: dict[str, int]
    facts: dict[str, str] = Field(default_factory=dict)
    notes: str | None = None


class AdminEfhcDepositIn(BaseModel):
    tx_hash: str = Field(..., min_length=1, max_length=255)


class AdminEfhcDepositOut(BaseModel):
    ok: bool
    detail: str | None = None
    error: str | None = None
    tx_hash: str
    amount: str
    global_id: str | None = None
    main_balance_after: str | None = None
    bonus_balance_after: str | None = None
    release_mode: str = "release_core_eligible"
    automation_mode: str = "operator_exception_path"
    release_gate_note: str = (
        
            'Основной путь депозитов автоматический. Ручная обработка '
            'предназначена только для подтверждённых исключительных '
            'случаев.'
        
    )


class AdminEfhcDepositsRuntimeOut(BaseModel):
    ok: bool
    release_mode: str = "release_core_eligible"
    automation_mode: str = "automated_with_operator_fallback"
    release_gate_note: str = (
        
            'Основной путь депозитов автоматический; администратор '
            'вмешивается только при ошибке, спорной операции или '
            'восстановлении.'
        
    )
    primary_path: str = "watcher_automation"
    fallback_path: str = "operator_exception_and_replay"
    pending_manual_count: int = 0
    error_retry_count: int = 0
    error_user_count: int = 0
    auto_credited_count: int = 0
    credited_efhc_operations_count: int = 0
    credited_efhc_total: str = "0.00000000"
    credited_efhc_30d: str = "0.00000000"
    credited_efhc_24h: str = "0.00000000"
    pending_intents_count: int = 0
    total_count: int = 0
    status_counters: dict[str, int] = Field(default_factory=dict)
    error_total: int = 0
    retry_waiting_count: int = 0
    unmatched_count: int = 0
    last_reconcile_success_at: str | None = None
    last_watcher_at: str | None = None
    last_watcher_status: str | None = None


class AdminEfhcDepositReplayOut(BaseModel):
    ok: bool
    tx_hash: str
    replay_status: str
    release_mode: str = "release_core_eligible"
    automation_mode: str = "automated_with_operator_fallback"
    release_gate_note: str = (
        "Повторная обработка использует тот же автоматический путь, "
        "что и обычная входящая операция."
    )


class AdminTonInboxItem(BaseModel):
    id: ApiLifetimeId
    tx_hash: str
    amount: str
    asset: str | None = None
    purpose: str | None = None
    memo: str | None = None
    from_address: str | None = None
    to_address: str | None = None
    status: str
    resolved_global_id: str | None = None
    parsed_tg_id: int | None = None
    parsed_sku: str | None = None
    retries_count: int = 0
    next_retry_at: datetime | None = None
    processed_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


class AdminTonInboxOut(BaseModel):
    ok: bool
    items: list[AdminTonInboxItem] = Field(default_factory=list)
    next_cursor_id: ApiLifetimeId | None = None


class AdminUnmatchedIncomingItem(BaseModel):
    id: ApiLifetimeId
    tx_hash: str
    asset: str
    amount: str
    from_address: str | None = None
    to_address: str | None = None
    memo: str | None = None
    reason: str | None = None
    resolved_global_id: str | None = None
    created_at: datetime


class AdminUnmatchedIncomingOut(BaseModel):
    ok: bool
    items: list[AdminUnmatchedIncomingItem] = Field(
        default_factory=list
    )
    next_cursor_id: ApiLifetimeId | None = None
