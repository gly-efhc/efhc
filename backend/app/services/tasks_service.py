from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, cast, get_args

from app.contracts.ads_task_policy import (
    AdTaskActivationError,
    ad_daily_limit,
    task_ads_meta,
)
from app.core.config_core import get_settings
from app.core.errors_core import (
    NotFoundError,
    TasksError,
    TelegramTaskActivationError,
    ValidationError,
)
from app.core.logging_core import get_logger
from app.crud import tasks_crud as crud
from app.deps import d8
from app.identity.auth_context import AuthContext
from app.identity.financial_write_owner import (
    FinancialWriteOwner,
    resolve_and_lock_financial_write_owner,
)
from app.identity.nonfinancial_owner import (
    NonFinancialReadOwner,
    resolve_nonfinancial_read_owner,
)
from app.identity.partner_task_attempt import (
    PARTNER_KINDS,
    PARTNER_PROOF_PREFIX,
    PartnerTaskActivationError,
    attempt_submission_id,
    new_partner_attempt,
    partner_failure,
    partner_task_config,
    read_partner_attempt,
    verify_partner_signature,
)
from app.identity.task_visit_attempt import (
    VISIT_PROOF_PREFIX,
    WebsiteVisitActivationError,
    decode_website_visit_attempt,
    issue_website_visit_attempt,
    require_website_visit_source,
    website_visit_failure,
    website_visit_target,
)
from app.integrations.telegram_bot_api import (
    TelegramAPI,
    TelegramTaskBotNotAdminError,
)
from app.lib.time import utcnow
from app.schemas.notification_preferences_schemas import (
    NotificationLanguage,
)
from app.services.notification_preferences_service import (
    read_synced_notification_language,
)
from app.services.transactions_service import (
    credit_user_bonus_from_bank,
    credit_user_bonus_from_bank_nocommit,
)
from sqlalchemy.ext.asyncio import AsyncSession

SUPPORTED_TEMPLATE_LANGS = (
    "en",
    "ru",
    "uk",
    "de",
    "fr",
    "es",
    "it",
    "tr",
    "pl",
    "da",
    "hi",
    "id",
    "sw",
    "pt",
    "ko",
    "ja",
)

_TEMPLATE_DEFAULTS: dict[str, dict[str, str]] = {
    "task_approve_prefix": {
        "en": "✅ Task approved.",
        "ru": "✅ Задание подтверждено.",
        "uk": "✅ Завдання підтверджено.",
        "de": "✅ Aufgabe bestätigt.",
        "fr": "✅ Tâche confirmée.",
        "es": "✅ Tarea confirmada.",
        "it": "✅ Attività confermata.",
        "tr": "✅ Görev onaylandı.",
        "pl": "✅ Zadanie potwierdzone.",
        "da": "✅ Opgaven er bekræftet.",
        "hi": "✅ कार्य की पुष्टि हो गई।",
        "id": "✅ Tugas dikonfirmasi.",
        "sw": "✅ Kazi imethibitishwa.",
        "pt": "✅ Tarefa confirmada.",
        "ko": "✅ 작업이 확인되었습니다.",
        "ja": "✅ タスクが承認されました。",
    },
    "task_reject_prefix": {
        "en": "⚠️ Task rejected.",
        "ru": "⚠️ Задание отклонено.",
        "uk": "⚠️ Завдання відхилено.",
        "de": "⚠️ Aufgabe abgelehnt.",
        "fr": "⚠️ Tâche refusée.",
        "es": "⚠️ Tarea rechazada.",
        "it": "⚠️ Attività rifiutata.",
        "tr": "⚠️ Görev reddedildi.",
        "pl": "⚠️ Zadanie odrzucone.",
        "da": "⚠️ Opgaven blev afvist.",
        "hi": "⚠️ कार्य अस्वीकृत किया गया।",
        "id": "⚠️ Tugas ditolak.",
        "sw": "⚠️ Kazi imekataliwa.",
        "pt": "⚠️ Tarefa rejeitada.",
        "ko": "⚠️ 작업이 거절되었습니다.",
        "ja": "⚠️ タスクが却下されました。",
    },
    "task_approve_fallback": {
        "en": "Task result confirmed.",
        "ru": "Результат задания подтвержден.",
        "uk": "Результат завдання підтверджено.",
        "de": "Das Ergebnis der Aufgabe wurde bestätigt.",
        "fr": "Le résultat de la tâche a été confirmé.",
        "es": "El resultado de la tarea fue confirmado.",
        "it": "Il risultato dell'attività è stato confermato.",
        "tr": "Görev sonucu doğrulandı.",
        "pl": "Wynik zadania został potwierdzony.",
        "da": "Opgavens resultat er bekræftet.",
        "hi": "कार्य का परिणाम पुष्टि कर दिया गया है।",
        "id": "Hasil tugas telah dikonfirmasi.",
        "sw": "Matokeo ya kazi yamehakikishwa.",
        "pt": "Resultado da tarefa confirmado.",
        "ko": "작업 결과가 확인되었습니다.",
        "ja": "タスクの結果が確認されました。",
    },
    "task_reject_fallback": {
        "en": "Task result was not confirmed.",
        "ru": "Выполнение не подтверждено.",
        "uk": "Виконання не підтверджено.",
        "de": "Die Ausführung wurde nicht bestätigt.",
        "fr": "L'exécution n'a pas été confirmée.",
        "es": "La ejecución no fue confirmada.",
        "it": "L'esecuzione non è stata confermata.",
        "tr": "Tamamlama doğrulanmadı.",
        "pl": "Wykonanie nie zostało potwierdzone.",
        "da": "Udførelsen blev ikke bekræftet.",
        "hi": "कार्य पूरा होने की पुष्टि नहीं हुई।",
        "id": "Penyelesaian tidak dikonfirmasi.",
        "sw": "Utekelezaji haujathibitishwa.",
        "pt": "A conclusão não foi confirmada.",
        "ko": "작업 완료가 확인되지 않았습니다.",
        "ja": "タスクの完了は確認されませんでした。",
    },
}


async def _begin_tx(db: AsyncSession) -> None:
    if getattr(db, "in_transaction", None) and db.in_transaction():
        await db.begin_nested()
    else:
        await db.begin()


logger = get_logger(__name__)
settings = get_settings()

# ------------------------------------------------------------------
# Внутренние DTO для страниц
# ------------------------------------------------------------------


@dataclass
class TaskItem:
    task_code: str
    title: str
    description: str | None
    bonus_efhc: Decimal
    is_repeatable: bool
    # available | done | cooldown | pending_check | disabled
    user_status: str
    icon: str | None = None
    meta: dict[str, Any] | None = None


@dataclass
class TasksPage:
    items: list[TaskItem]
    next_after: dict[str, Any] | None


@dataclass
class TaskBonusLogItem:
    id: int
    ts: datetime
    task_code: str
    amount_bonus_efhc: Decimal
    idempotency_key: str


@dataclass
class TaskBonusLogPage:
    items: list[TaskBonusLogItem]
    next_after_id: int | None


# ------------------------------------------------------------------
# SQL — осознанно без ORM, ради прозрачности и контроля
# Таблицы (миграции должны это создать):
# • {schema}.tasks
# (task_code TEXT PK, title TEXT, description TEXT NULL,
# bonus_efhc NUMERIC(30,8), is_repeatable BOOL, is_active BOOL,
# cooldown_sec INT NULL, type TEXT, icon TEXT NULL, meta JSONB NULL)
# • {schema}.user_tasks_status
# (global_id BIGINT, task_code TEXT, status TEXT,
# last_completed_at TIMESTAMPTZ NULL,
# next_available_at TIMESTAMPTZ NULL, UNIQUE(global_id, task_code))
# • {schema}.task_bonus_log
# (id BIGSERIAL PK, global_id BIGINT, ts TIMESTAMPTZ, task_code TEXT,
# amount_bonus_efhc NUMERIC(30,8), idempotency_key TEXT UNIQUE)
# • {schema}.task_complete_lock
# Поля: id BIGSERIAL PK, idempotency_key TEXT UNIQUE,
# global_id BIGINT, task_code ...
# TEXT,
# created_at TIMESTAMPTZ, updated_at TIMESTAMPTZ,
# credited BOOL DEFAULT FALSE)
# ------------------------------------------------------------------

_SQL_LIST_TASKS = crud._SQL_LIST_TASKS

_SQL_USER_TASK_STATUS = crud._SQL_USER_TASK_STATUS

_SQL_USER_TASK_STATUSES = crud._SQL_USER_TASK_STATUSES

_SQL_UPDATE_USER_TASK_STATUS = crud._SQL_UPDATE_USER_TASK_STATUS

_SQL_INSERT_USER_TASK_STATUS = crud._SQL_INSERT_USER_TASK_STATUS

_SQL_INSERT_REWARD_LOG = crud._SQL_INSERT_REWARD_LOG

_SQL_SELECT_REWARD_LOG_BY_IDK = crud._SQL_SELECT_REWARD_LOG_BY_IDK

_SQL_LIST_REWARD_LOG = crud._SQL_LIST_REWARD_LOG

_SQL_SUM_REWARD_LOG = crud._SQL_SUM_REWARD_LOG

_SQL_LOCK_UPSERT = crud._SQL_LOCK_UPSERT

_SQL_LOCK_SELECT_FOR_UPDATE = crud._SQL_LOCK_SELECT_FOR_UPDATE

_SQL_LOCK_SET_CREDITED = crud._SQL_LOCK_SET_CREDITED

_SQL_GET_TASK = crud._SQL_GET_TASK

# ------------------------------------------------------------------
# Вспомогательные функции
# ------------------------------------------------------------------


def _now_utc() -> datetime:
    """Возвращает текущее UTC-время."""
    return cast(datetime, utcnow())


def _as_task_item_row(row: Any, user_status: str) -> TaskItem:
    """Преобразует строку SQL-выборки в TaskItem."""
    return TaskItem(
        task_code=str(row[0]),
        title=str(row[1]),
        description=(row[2] if row[2] is not None else None),
        bonus_efhc=d8(row[3] or 0),
        is_repeatable=bool(row[4]),
        user_status=user_status,
        icon=(row[8] if row[8] is not None else None),
        meta=(row[9] if row[9] is not None else None),
    )


def _calc_user_status(
    base_status: str | None,
    next_available_at: datetime | None,
) -> str:
    """Нормализует статус пользователя."""
    if base_status == "pending_check":
        return "pending_check"
    if next_available_at and next_available_at > _now_utc():
        return "cooldown"
    return base_status or "available"


async def _resolve_task_read_owner(
    db: AsyncSession,
    *,
    global_id: int,
) -> NonFinancialReadOwner:
    return await resolve_nonfinancial_read_owner(
        db,
        global_id=int(global_id),
    )


async def _resolve_task_write_owner(
    db: AsyncSession,
    *,
    global_id: int,
) -> FinancialWriteOwner:
    return await resolve_and_lock_financial_write_owner(
        db,
        global_id=int(global_id),
    )


def _task_owner_params(*, global_id: int) -> dict[str, int]:
    return {"global_id": int(global_id)}


async def _upsert_user_task_status(
    db: AsyncSession,
    *,
    global_id: int,
    task_code: str,
    status: str,
    last_completed_at: datetime | None,
    next_available_at: datetime | None,
) -> None:
    params: dict[str, Any] = {
        **_task_owner_params(global_id=global_id),
        "code": task_code,
        "status": status,
        "lca": last_completed_at,
        "naa": next_available_at,
    }
    updated = await crud.update_user_task_status_runtime(db, params)
    if updated.first() is not None:
        return
    await crud.insert_user_task_status_runtime(db, params)


# ------------------------------------------------------------------
# Публичное API сервиса — список заданий
# ------------------------------------------------------------------


async def list_available_tasks(
    db: AsyncSession,
    *,
    global_id: int,
    limit: int = 50,
    after: dict[str, Any] | None = None,
) -> TasksPage:
    """Вернуть задания по canonical owner без provider lock-in."""
    owner = await _resolve_task_read_owner(
        db,
        global_id=global_id,
    )
    owner_params = _task_owner_params(global_id=owner.global_id)
    lim = max(1, min(200, int(limit)))
    after_code = after.get("after_code") if after else None
    rows = (
        await crud.list_tasks_runtime(
            db, {"after_code": after_code, "lim": lim}
        )
    ).fetchall()
    codes = [str(row[0]) for row in rows]
    status_by_code: dict[str, tuple[Any, Any, Any]] = {}
    if codes:
        status_rows = (
            await crud.user_task_statuses_runtime(
                db, {**owner_params, "codes": codes}
            )
        ).fetchall()
        status_by_code = {
            str(row[0]): (row[1], row[2], row[3]) for row in status_rows
        }

    items: list[TaskItem] = []
    last_code: str | None = None
    for row in rows:
        code = str(row[0])
        status_row = status_by_code.get(code)
        base_status = status_row[0] if status_row else None
        next_available = status_row[2] if status_row else None
        status = _calc_user_status(base_status, next_available)
        items.append(_as_task_item_row(row, status))
        last_code = code
    next_after = None
    if rows and len(rows) == lim:
        next_after = {"after_code": last_code}
    return TasksPage(items=items, next_after=next_after)


# ------------------------------------------------------------------
# Публичное API сервиса — завершение задания (join_channel/watch_ad)
# ------------------------------------------------------------------


async def complete_task(
    db: AsyncSession,
    *,
    global_id: int,
    task_code: str,
    proof: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    """Идемпотентно завершить задание canonical owner."""
    _ = proof
    if not idempotency_key or not idempotency_key.strip():
        raise ValueError("idempotency_key is required")
    idk = idempotency_key.strip()
    owner = await _resolve_task_write_owner(
        db,
        global_id=global_id,
    )
    owner_params = _task_owner_params(global_id=owner.global_id)

    try:
        await _begin_tx(db)
        await crud.lock_upsert_runtime(
            db,
            {
                **owner_params,
                "idk": idk,
                "code": task_code,
            },
        )
        lock = (
            await crud.lock_select_for_update_runtime(db, {"idk": idk})
        ).fetchone()
        if not lock:
            await db.rollback()
            raise RuntimeError("failed to acquire tasks lock")
        if bool(lock[2]):
            await db.commit()
            previous = (
                await crud.select_reward_log_by_idk_runtime(
                    db, {"idk": idk}
                )
            ).fetchone()
            if previous:
                return {
                    "ok": True,
                    "task_code": str(previous[2]),
                    "bonus_efhc": d8(previous[3] or 0),
                    "user_bonus_balance": None,
                    "replayed": True,
                }
            return {
                "ok": True,
                "task_code": task_code,
                "bonus_efhc": Decimal("0"),
                "user_bonus_balance": None,
                "replayed": True,
            }
        await db.commit()
    except Exception:
        try:
            await db.rollback()
        except Exception:
            logger.debug(
                "tasks_service: lock rollback failed",
                exc_info=True,
            )
        raise

    task_row = (
        await crud.get_task_runtime(db, {"code": task_code})
    ).fetchone()
    if not task_row:
        raise ValueError("task not found")
    if not bool(task_row[5]):
        raise ValueError("task is disabled")

    task_type = str(task_row[7] or "").strip()
    bonus_amount = d8(task_row[3] or 0)
    cooldown_sec = int(task_row[6] or 0)
    meta = task_row[9] or {}
    status_row = (
        await crud.user_task_status_runtime(
            db, {**owner_params, "code": task_code}
        )
    ).fetchone()
    last_completed_at = status_row[1] if status_row else None
    next_available_at = status_row[2] if status_row else None
    if next_available_at and next_available_at > _now_utc():
        raise ValueError("task is in cooldown")
    if status_row and not bool(task_row[4]):
        raise ValueError("task is one-time and already completed")

    if task_type == "join_channel":
        if _explicit_telegram_audience(meta):
            raise ValueError(
                "configured Telegram tasks require canonical claim"
            )
        if owner.provider_tg_id is None:
            raise ValueError("tg_provider_required")
        if isinstance(meta, dict) and isinstance(
            meta.get("channels"), list
        ):
            required = [
                str(item).strip()
                for item in meta["channels"]
                if str(item).strip()
            ]
        else:
            raw = getattr(settings, "REQUIRED_CHANNELS", "") or ""
            required = [
                item.strip() for item in raw.split(",") if item.strip()
            ]
        if not required:
            raise ValueError("task misconfigured: no channels")
        api = TelegramAPI()
        try:
            checks = await api.batch_is_user_subscribed(
                tg_id=owner.provider_tg_id,
                chats=required,
            )
        except Exception as err:
            logger.warning(
                "tasks_service: Telegram API failed",
                exc_info=True,
            )
            raise ValueError("telegram_api_unavailable") from err
        missing = [item.chat for item in checks if not item.subscribed]
        if missing:
            raise ValueError(
                "user is not subscribed to: " + ", ".join(missing)
            )
        return await _credit_bonus_and_finalize(
            db,
            global_id=owner.global_id,
            task_code=task_code,
            bonus_amount=bonus_amount,
            idempotency_key=idk,
            cooldown_sec=cooldown_sec,
        )

    if task_type == "watch_ad":
        await _upsert_user_task_status(
            db,
            global_id=owner.global_id,
            task_code=task_code,
            status="pending_check",
            last_completed_at=last_completed_at,
            next_available_at=None,
        )
        await db.commit()
        return {
            "ok": True,
            "task_code": task_code,
            "bonus_efhc": Decimal("0"),
            "user_bonus_balance": None,
            "replayed": False,
        }
    raise ValueError("unsupported task type")


# ------------------------------------------------------------------
# Публичное API — завершение рекламной сессии по колбэку провайдера
# ------------------------------------------------------------------


async def confirm_ad_view_and_credit(
    db: AsyncSession,
    *,
    global_id: int,
    task_code: str,
    provider: str,
    provider_ref: str,
    bonus_efhc: Decimal,
    idempotency_key: str,
) -> dict[str, Any]:
    """Начислить canonical owner бонус по callback провайдера."""
    _ = provider, provider_ref
    if not idempotency_key or not idempotency_key.strip():
        raise ValueError("idempotency_key is required")
    idk = idempotency_key.strip()
    owner = await _resolve_task_write_owner(
        db,
        global_id=global_id,
    )
    owner_params = _task_owner_params(global_id=owner.global_id)
    try:
        await _begin_tx(db)
        await crud.lock_upsert_runtime(
            db,
            {
                **owner_params,
                "idk": idk,
                "code": task_code,
            },
        )
        lock = (
            await crud.lock_select_for_update_runtime(db, {"idk": idk})
        ).fetchone()
        if not lock:
            await db.rollback()
            raise RuntimeError("failed to acquire tasks lock")
        if bool(lock[2]):
            await db.commit()
            previous = (
                await crud.select_reward_log_by_idk_runtime(
                    db, {"idk": idk}
                )
            ).fetchone()
            if previous:
                return {
                    "ok": True,
                    "task_code": str(previous[2]),
                    "bonus_efhc": d8(previous[3] or 0),
                    "user_bonus_balance": None,
                    "replayed": True,
                }
            return {
                "ok": True,
                "task_code": task_code,
                "bonus_efhc": Decimal("0"),
                "user_bonus_balance": None,
                "replayed": True,
            }
        await db.commit()
    except Exception:
        try:
            await db.rollback()
        except Exception:
            logger.debug(
                "tasks_service: ad rollback failed",
                exc_info=True,
            )
        raise

    task_row = (
        await crud.get_task_runtime(db, {"code": task_code})
    ).fetchone()
    if not task_row:
        raise ValueError("task not found")
    if not bool(task_row[5]):
        raise ValueError("task is disabled")
    if str(task_row[7] or "").strip() != "watch_ad":
        raise ValueError("task type mismatch for ad confirmation")
    return await _credit_bonus_and_finalize(
        db,
        global_id=owner.global_id,
        task_code=task_code,
        bonus_amount=d8(bonus_efhc or 0),
        idempotency_key=idk,
        cooldown_sec=int(task_row[6] or 0),
        completion_status="available",
    )


# ------------------------------------------------------------------
# Публичное API сервиса — история бонусов
# ------------------------------------------------------------------


async def list_task_bonus_log(
    db: AsyncSession,
    *,
    global_id: int,
    limit: int = 50,
    after_id: int | None = None,
) -> TaskBonusLogPage:
    """Вернуть историю task rewards canonical owner."""
    owner = await _resolve_task_read_owner(
        db,
        global_id=global_id,
    )
    params: dict[str, Any] = {
        **_task_owner_params(global_id=owner.global_id),
        "after_id": after_id,
        "lim": max(1, min(200, int(limit))),
    }
    rows = (await crud.list_reward_log_runtime(db, params)).fetchall()
    items: list[TaskBonusLogItem] = []
    last_id: int | None = None
    for row in rows:
        row_id, ts, code, amount, idk = row
        items.append(
            TaskBonusLogItem(
                id=int(row_id),
                ts=ts,
                task_code=str(code),
                amount_bonus_efhc=d8(amount or 0),
                idempotency_key=str(idk),
            )
        )
        last_id = int(row_id)
    next_id = None if len(rows) < int(params["lim"]) else last_id
    return TaskBonusLogPage(
        items=items,
        next_after_id=next_id,
    )


async def get_task_bonus_earned_total(
    db: AsyncSession,
    *,
    global_id: int,
) -> Decimal:
    (
        'Вернуть lifetime EFHCb по Tasks/ADS из canonical reward '
        'ledger.'
    )
    owner = await _resolve_task_read_owner(db, global_id=global_id)
    value = (
        await crud.sum_reward_log_runtime(
            db, _task_owner_params(global_id=owner.global_id)
        )
    ).scalar()
    return cast(Decimal, d8(value or 0))


async def _credit_bonus_and_finalize(
    db: AsyncSession,
    *,
    global_id: int,
    task_code: str,
    bonus_amount: Decimal,
    idempotency_key: str,
    cooldown_sec: int,
    completion_status: str | None = None,
) -> dict[str, Any]:
    """Кредитовать и финализировать task по canonical owner."""
    bonus = d8(bonus_amount or 0)
    await credit_user_bonus_from_bank(
        db=db,
        global_id=int(global_id),
        amount=bonus,
        reason=f"task_bonus:{task_code}",
        idempotency_key=idempotency_key,
        meta={"task_code": task_code},
    )
    await crud.insert_reward_log_runtime(
        db,
        {
            **_task_owner_params(global_id=global_id),
            "code": task_code,
            "amt": str(bonus),
            "idk": idempotency_key,
        },
    )
    next_available = None
    if completion_status:
        status = str(completion_status)
    elif cooldown_sec > 0:
        next_available = _now_utc() + timedelta(
            seconds=int(cooldown_sec)
        )
        status = "cooldown"
    else:
        status = "done"
    await _upsert_user_task_status(
        db,
        global_id=global_id,
        task_code=task_code,
        status=status,
        last_completed_at=_now_utc(),
        next_available_at=next_available,
    )
    await crud.lock_set_credited_runtime(db, {"idk": idempotency_key})
    await db.commit()
    return {
        "ok": True,
        "task_code": task_code,
        "bonus_efhc": bonus,
        "user_bonus_balance": None,
        "replayed": False,
    }


# ----------------------------------------------------------------------
# Admin API (используется backend/app/routes/admin_tasks_routes.py)
# Канон:
# - LEGACY runtime: global_id используется до перехода задач.
#   Целевой owner key — канонический global_id.
# - Денежные начисления только через transactions_service (банк).
# - Для операций записи: обязательный commit().
# ----------------------------------------------------------------------

from app.models.tasks_models import (  # noqa: E402
    Task,
)


class TaskDeleteBlockedError(RuntimeError):
    """Удаление задания заблокировано из-за сохранённой истории."""

    def __init__(self, blockers: dict[str, int]) -> None:
        self.blockers = blockers
        super().__init__("У задания есть связанная история")


class TaskCodeChangeBlockedError(RuntimeError):
    """Изменение task code заблокировано из-за сохранённой истории."""

    def __init__(self, blockers: dict[str, int]) -> None:
        self.blockers = blockers
        super().__init__("Код задания уже связан с историей")


async def _task_history_blockers(
    db: AsyncSession,
    *,
    task_id: int,
    task_code: str,
) -> dict[str, int]:
    """Вернуть счётчики истории, запрещающей destructive-операции."""
    return await crud.read_task_history_blockers(
        db, task_id=task_id, task_code=task_code
    )


def _task_admin_dict(obj: Task) -> dict[str, Any]:
    """Сериализовать полную canonical-модель задания для Admin UI."""
    return {
        "id": int(obj.id),
        "code": str(obj.code),
        "title": obj.title,
        "description": obj.description,
        "is_active": bool(obj.active),
        "bonus_efhc": str(d8(obj.bonus_efhc)),
        "kind": str(obj.type),
        "price_usd_hint": (
            str(d8(obj.price_usd_hint))
            if obj.price_usd_hint is not None
            else None
        ),
        "limit_per_user": int(obj.limit_per_user),
        "total_limit": (
            int(obj.total_limit)
            if obj.total_limit is not None
            else None
        ),
        "performed_count": int(obj.performed_count),
        "proof_type": obj.proof_type,
        "proof_hint": obj.proof_hint,
        "meta": obj.meta,
        "created_at": obj.created_at,
        "updated_at": obj.updated_at,
    }


_TASK_AUDIENCE_LANGUAGES = frozenset(get_args(NotificationLanguage))


def _explicit_telegram_audience(meta: Any) -> bool:
    return isinstance(meta, dict) and (
        "audience_languages" in meta
        or meta.get("audience_language") is not None
    )


def _telegram_task_audience(meta: Any) -> tuple[str, ...]:
    (
        '[] explicitly means everyone; the prior single-language '
        'metadata remains readable.'
    )
    if not isinstance(meta, dict):
        return ()
    if "audience_languages" in meta:
        values = meta["audience_languages"]
        if meta.get("audience_language") is not None or not isinstance(
            values, list
        ):
            raise ValueError("telegram_audience_invalid")
    else:
        previous = meta.get("audience_language")
        values = [] if previous is None else [previous]
    if (
        len(values) > len(_TASK_AUDIENCE_LANGUAGES)
        or any(
            not isinstance(value, str)
            or value not in _TASK_AUDIENCE_LANGUAGES
            for value in values
        )
        or len(set(values)) != len(values)
    ):
        raise ValueError("telegram_audience_invalid")
    return tuple(values)


def _validate_telegram_audience(kind: str, meta: Any) -> None:
    if kind == "join_channel":
        try:
            _telegram_task_audience(meta)
        except ValueError:
            raise TelegramTaskActivationError(
                "telegram_audience_invalid"
            ) from None


def _configured_telegram_channels(meta: Any) -> list[str]:
    channels = meta.get("channels") if isinstance(meta, dict) else None
    return (
        [
            item.strip()
            for item in channels
            if isinstance(item, str) and item.strip()
        ]
        if isinstance(channels, list)
        else []
    )


async def _require_telegram_task_activation(meta: Any) -> None:
    channels = _configured_telegram_channels(meta)
    if not channels:
        raise TelegramTaskActivationError("telegram_target_missing")
    try:
        await TelegramAPI().require_chat_administrator(chats=channels)
    except TelegramTaskBotNotAdminError:
        raise TelegramTaskActivationError(
            "telegram_bot_not_admin"
        ) from None
    except Exception:
        raise TelegramTaskActivationError(
            "telegram_verification_unavailable"
        ) from None


async def _require_ad_task_activation(
    db: AsyncSession, meta: Any
) -> None:
    from app.services.ads.config_service import load_provider_config
    from app.services.ads.provider_registry import (
        RUNTIME_PROVIDER_CODES,
        TON_PROVIDER_CODES,
    )

    ads = task_ads_meta(meta if isinstance(meta, dict) else None)
    primary = str(ads.get("primary_provider") or "").strip().lower()
    if (
        primary not in TON_PROVIDER_CODES
        or primary not in RUNTIME_PROVIDER_CODES
    ):
        raise AdTaskActivationError()
    config = await load_provider_config(db, primary)
    if not (
        config.enabled
        and config.miniapp_enabled
        and config.rewarded_enabled
        and config.is_configured()
    ):
        raise AdTaskActivationError()


async def admin_create_task(
    db: AsyncSession,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Создать задание из полной canonical Admin-модели."""
    code = str(payload.get("code") or "").strip()
    if not code:
        raise ValueError("code обязателен для нового задания")

    obj = Task(
        code=code,
        title=str(payload.get("title") or "").strip(),
        description=payload.get("description"),
        type=str(
            payload.get("kind") or payload.get("type") or "custom"
        ).strip(),
        active=bool(payload.get("is_active", True)),
        bonus_efhc=d8(
            payload.get("bonus_efhc")
            or settings.TASK_REWARD_BONUS_EFHC_DEFAULT
        ),
        price_usd_hint=(
            d8(payload["price_usd_hint"])
            if payload.get("price_usd_hint") not in (None, "")
            else None
        ),
        limit_per_user=int(payload.get("limit_per_user", 1)),
        total_limit=(
            int(payload["total_limit"])
            if payload.get("total_limit") not in (None, "")
            else None
        ),
        proof_type=payload.get("proof_type"),
        proof_hint=payload.get("proof_hint"),
        meta=payload.get("meta"),
    )
    _validate_telegram_audience(obj.type, obj.meta)
    if obj.active and obj.type == "join_channel":
        await _require_telegram_task_activation(obj.meta)
    if (
        obj.active
        and obj.type == "visit"
        and (
            obj.limit_per_user != 1
            or website_visit_target(obj.type, obj.code, obj.meta)
            is None
        )
    ):
        raise WebsiteVisitActivationError()
    if obj.active and obj.type == "watch_ad":
        await _require_ad_task_activation(db, obj.meta)
    if (
        obj.active
        and obj.type in PARTNER_KINDS
        and (
            obj.limit_per_user != 1
            or obj.bonus_efhc <= 0
            or (
                payload.get("bonus_efhc") is not None
                and d8(payload["bonus_efhc"]) <= 0
            )
            or partner_task_config(obj.type, obj.meta) is None
        )
    ):
        raise PartnerTaskActivationError()
    crud.stage_admin_task(db, obj)
    await db.commit()
    await crud.refresh_admin_task(db, obj)
    return _task_admin_dict(obj)


async def admin_get_task(
    db: AsyncSession,
    task_id: int,
) -> dict[str, Any] | None:
    """Получить полную Admin-модель задания."""
    row = await crud.read_admin_task(db, task_id)
    if not row:
        return None
    return _task_admin_dict(row)


async def admin_list_tasks(
    db: AsyncSession,
    *,
    limit: int = 50,
    after: dict[str, Any] | None = None,
    q: str | None = None,
    active: bool | None = None,
) -> dict[str, Any]:
    """Получить каталог заданий с курсорной пагинацией."""
    lim = max(1, min(200, int(limit)))
    after_id = None
    if after and after.get("after_id") is not None:
        try:
            raw_after = after.get("after_id")
            after_id = None if raw_after is None else int(raw_after)
        except Exception:
            after_id = None

    rows = await crud.read_admin_tasks(
        db, lim=lim, after_id=after_id, q=q, active=active
    )
    items = [_task_admin_dict(t) for t in rows]
    last_id = int(rows[-1].id) if rows else None
    next_after = last_id if rows and len(rows) == lim else None
    return {"items": items, "next_after": next_after}


async def admin_update_task(
    db: AsyncSession,
    task_id: int,
    payload: dict[str, Any],
) -> dict[str, Any] | None:
    """Частично обновить задание без изменения runtime-статистики."""
    t = await crud.read_admin_task_for_update(db, task_id)
    if not t:
        return None

    next_active = (
        bool(payload["is_active"])
        if payload.get("is_active") is not None
        else t.active
    )
    next_kind = (
        str(payload["kind"]).strip()
        if payload.get("kind") is not None
        else t.type
    )
    next_meta = payload.get("meta", t.meta)
    _validate_telegram_audience(next_kind, next_meta)
    if (
        next_active
        and next_kind == "join_channel"
        and (
            not t.active
            or t.type != "join_channel"
            or _configured_telegram_channels(next_meta)
            != _configured_telegram_channels(t.meta)
            or _explicit_telegram_audience(next_meta)
            != _explicit_telegram_audience(t.meta)
            or _telegram_task_audience(next_meta)
            != _telegram_task_audience(t.meta)
        )
    ):
        await _require_telegram_task_activation(next_meta)

    if (
        next_active
        and next_kind == "visit"
        and (
            not t.active
            or t.type != "visit"
            or t.code == "demo_website_visit"
            or isinstance(next_meta, dict)
            and isinstance(next_meta.get("template"), dict)
            and next_meta["template"].get("id") == "website_visit"
        )
        and (
            int(
                payload["limit_per_user"]
                if payload.get("limit_per_user") is not None
                else t.limit_per_user
            )
            != 1
            or website_visit_target(
                next_kind,
                str(payload.get("code") or t.code).strip(),
                next_meta,
            )
            is None
        )
    ):
        raise WebsiteVisitActivationError()

    if (
        next_active
        and next_kind == "watch_ad"
        and (
            not t.active
            or t.type != "watch_ad"
            or task_ads_meta(
                next_meta if isinstance(next_meta, dict) else None
            ).get("primary_provider")
            != task_ads_meta(
                t.meta if isinstance(t.meta, dict) else None
            ).get("primary_provider")
        )
    ):
        await _require_ad_task_activation(db, next_meta)
    if (
        next_active
        and next_kind in PARTNER_KINDS
        and (
            int(
                payload["limit_per_user"]
                if payload.get("limit_per_user") is not None
                else t.limit_per_user
            )
            != 1
            or d8(
                payload["bonus_efhc"]
                if payload.get("bonus_efhc") is not None
                else t.bonus_efhc
            )
            <= 0
            or partner_task_config(next_kind, next_meta) is None
        )
    ):
        raise PartnerTaskActivationError()

    if "code" in payload and payload["code"] is not None:
        new_code = str(payload["code"]).strip()
        if new_code and new_code != t.code:
            blockers = await _task_history_blockers(
                db,
                task_id=int(t.id),
                task_code=str(t.code),
            )
            if any(blockers.values()):
                raise TaskCodeChangeBlockedError(blockers)
            t.code = new_code
    if "title" in payload and payload["title"] is not None:
        t.title = str(payload["title"]).strip()
    if "description" in payload:
        t.description = payload.get("description")
    if "is_active" in payload and payload["is_active"] is not None:
        t.active = bool(payload["is_active"])
    if "bonus_efhc" in payload and payload["bonus_efhc"] is not None:
        t.bonus_efhc = d8(payload["bonus_efhc"])
    if "kind" in payload and payload["kind"] is not None:
        t.type = str(payload["kind"]).strip()
    if "price_usd_hint" in payload:
        raw_price = payload.get("price_usd_hint")
        t.price_usd_hint = (
            d8(raw_price) if raw_price not in (None, "") else None
        )
    if (
        "limit_per_user" in payload
        and payload["limit_per_user"] is not None
    ):
        t.limit_per_user = int(payload["limit_per_user"])
    if "total_limit" in payload:
        raw_total = payload.get("total_limit")
        t.total_limit = (
            int(raw_total) if raw_total not in (None, "") else None
        )
    if "proof_type" in payload:
        t.proof_type = payload.get("proof_type")
    if "proof_hint" in payload:
        t.proof_hint = payload.get("proof_hint")
    if "meta" in payload:
        t.meta = payload.get("meta")
    await db.commit()
    await crud.refresh_admin_task(db, t)
    return _task_admin_dict(t)


async def admin_delete_task(db: AsyncSession, task_id: int) -> bool:
    """Удалить только задание без какой-либо связанной истории."""
    t = await crud.read_admin_task_for_update(db, task_id)
    if not t:
        return False
    blockers = await _task_history_blockers(
        db,
        task_id=int(t.id),
        task_code=str(t.code),
    )
    if any(blockers.values()):
        raise TaskDeleteBlockedError(blockers)
    await crud.delete_admin_task_row(db, t)
    await db.commit()
    return True


async def admin_list_submissions(
    db: AsyncSession,
    *,
    task_id: int | None = None,
    limit: int = 50,
    after: dict[str, Any] | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    lim = max(1, min(200, int(limit)))
    after_id = None
    if after and after.get("after_id") is not None:
        try:
            raw_after = after.get("after_id")
            after_id = None if raw_after is None else int(raw_after)
        except Exception:
            after_id = None
    rows = await crud.read_admin_submissions(
        db, lim=lim, after_id=after_id, task_id=task_id, status=status
    )
    items = []
    last_id = None
    for s in rows:
        last_id = int(s.id)
        items.append(
            {
                "id": int(s.id),
                "task_id": int(s.task_id),
                "global_id": f"{int(s.global_id):010d}",
                "status": str(s.status),
                "proof_text": s.proof_text,
                "proof_url": s.proof_url,
                "submitted_at": s.created_at,
                "reviewed_at": (
                    None
                    if s.moderator_global_id is None
                    else s.updated_at
                ),
                "bonus_efhc": (
                    str(d8(s.bonus_amount_efhc))
                    if s.bonus_amount_efhc is not None
                    else None
                ),
                "moderator_global_id": (
                    f"{int(s.moderator_global_id):010d}"
                    if s.moderator_global_id is not None
                    else None
                ),
                "moderator_note": s.moderator_note,
            }
        )
    next_after = last_id if rows and len(rows) == lim else None
    return {"items": items, "next_after": next_after}


def _normalize_template_lang(lang: str | None) -> str:
    lc = str(lang or "").strip().lower()
    if lc.startswith("uk"):
        return "uk"
    if lc.startswith("ru"):
        return "ru"
    if lc.startswith("en"):
        return "en"
    if lc.startswith("de"):
        return "de"
    if lc.startswith("fr"):
        return "fr"
    if lc.startswith("es"):
        return "es"
    if lc.startswith("it"):
        return "it"
    if lc.startswith("tr"):
        return "tr"
    if lc.startswith("pl"):
        return "pl"
    if lc.startswith("da"):
        return "da"
    if lc.startswith("hi"):
        return "hi"
    if lc.startswith("id"):
        return "id"
    if lc.startswith("sw"):
        return "sw"
    if lc.startswith("pt"):
        return "pt"
    if lc.startswith("ko"):
        return "ko"
    if lc.startswith("ja"):
        return "ja"
    return "ru"


def _default_template_value(
    key: str,
    *,
    lang: str,
) -> str | None:
    variants = _TEMPLATE_DEFAULTS.get(str(key), {})
    return variants.get(lang) or variants.get("ru")


async def _get_user_template_lang(
    db: AsyncSession,
    *,
    global_id: int,
) -> str:
    row = (
        await crud.read_user_template_metadata(
            db, {"global_id": int(global_id)}
        )
    ).first()
    if not row or not isinstance(row[0], dict):
        return "ru"
    meta = row[0]
    for key in (
        "lang",
        "language",
        "language_code",
        "ui_lang",
        "preferred_language",
    ):
        value = meta.get(key)
        if value:
            return _normalize_template_lang(str(value))
    return "ru"


async def _get_system_template(
    db: AsyncSession,
    *,
    key: str,
    lang: str | None = None,
) -> str | None:
    norm_lang = _normalize_template_lang(lang)
    search_keys = [f"{key}.{norm_lang}"]
    if norm_lang != "ru":
        search_keys.append(f"{key}.ru")
    search_keys.append(str(key))
    for lookup in search_keys:
        row = (
            await crud.read_system_template_content(db, {"key": lookup})
        ).first()
        if not row:
            continue
        value = row[0]
        if value is None:
            continue
        cleaned = str(value).strip()
        if cleaned:
            return cleaned
    return _default_template_value(str(key), lang=norm_lang)


async def _notify_task_submission(
    db: AsyncSession,
    *,
    global_id: int,
    recipient_tg_id: int | None,
    approved: bool,
    note: str | None,
) -> None:
    (
        'Best-effort Telegram delivery; вызывается только после DB '
        'commit.'
    )

    if not note:
        return
    try:
        from app.bot.bot import get_bot

        lang = await _get_user_template_lang(
            db,
            global_id=int(global_id),
        )
        if recipient_tg_id is None:
            row = (
                await crud.read_verified_telegram_subject(
                    db, {"global_id": int(global_id)}
                )
            ).first()
            recipient_tg_id = (
                int(row[0]) if row and row[0] is not None else None
            )
        if recipient_tg_id is None:
            return
        prefix_key = (
            "task_approve_prefix" if approved else "task_reject_prefix"
        )
        prefix = await _get_system_template(
            db,
            key=prefix_key,
            lang=lang,
        )
        text_out = str(note) if not prefix else f"{prefix} {note}"
        bot = get_bot()
        await bot.send_message(
            chat_id=int(recipient_tg_id),
            text=text_out,
        )
    except Exception:
        logger.warning(
            "task moderation post-commit Telegram delivery failed",
            exc_info=True,
        )


async def moderate_submission_and_pay(
    db: AsyncSession,
    *,
    submission_id: int,
    approve: bool,
    moderator_global_id: int,
    moderator_note: str | None = None,
    bonus_override_efhc: Decimal | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Атомарно модерировать заявку и, при approve, выплатить EFHCb."""

    from app.services.admin.admin_logging import AdminLogger
    from app.services.admin.admin_notifications import AdminNotifier

    sub = await crud.read_submission_for_moderation(db, submission_id)
    if not sub:
        raise ValueError("submission not found")
    if str(sub.status) in ("approved", "rejected") or bool(sub.paid):
        raise ValueError("submission already finalized")
    if str(sub.proof_text or "").startswith(VISIT_PROOF_PREFIX):
        raise ValueError(
            "website redirect attempts require canonical owner claim"
        )
    if str(sub.proof_text or "").startswith(PARTNER_PROOF_PREFIX):
        raise ValueError(
            "partner attempts require signed partner confirmation"
        )

    template_key = (
        "task_approve_fallback" if approve else "task_reject_fallback"
    )
    lang = await _get_user_template_lang(
        db,
        global_id=int(sub.global_id),
    )
    note = (moderator_note or "").strip() or await _get_system_template(
        db,
        key=template_key,
        lang=lang,
    )
    action = (
        "TASK_SUBMISSION_APPROVE"
        if approve
        else "TASK_SUBMISSION_REJECT"
    )
    event = (
        "TASK_SUBMISSION_APPROVED"
        if approve
        else "TASK_SUBMISSION_REJECTED"
    )
    notification_message = (
        f"Заявка задания #{int(sub.id)}: "
        f"{'подтверждена' if approve else 'отклонена'}"
    )
    notification_id: int | None = None

    if not approve:
        sub.status = "rejected"
        sub.moderator_global_id = int(moderator_global_id)
        sub.moderator_note = note
        await AdminLogger.write(
            db,
            actor_global_id=int(moderator_global_id),
            action=action,
            entity="task_submission",
            entity_id=int(sub.id),
            details=(
                f"task_id={int(sub.task_id)}; "
                f"idempotency_key={str(idempotency_key or '').strip()}"
            ),
            required=True,
        )
        notification_id = await AdminNotifier.notify_generic(
            db,
            event=event,
            message=notification_message,
            payload_json=(
                f'{{"submission_id":{int(sub.id)},'
                f'"task_id":{int(sub.task_id)},'
                f'"global_id":{int(sub.global_id)}}}'
            ),
            send_telegram=False,
        )
        await db.commit()
        await _notify_task_submission(
            db,
            global_id=int(sub.global_id),
            recipient_tg_id=(
                int(sub.tg_id) if sub.tg_id is not None else None
            ),
            approved=False,
            note=note,
        )
        try:
            await AdminNotifier.send_telegram_after_commit(
                notification_id=int(notification_id),
                event=event,
                message=notification_message,
            )
        except Exception:
            logger.warning(
                "task moderation Admin Telegram delivery failed",
                exc_info=True,
            )
        return {
            "ok": True,
            "status": "rejected",
            "proof_text": sub.proof_text,
            "proof_url": sub.proof_url,
            "submitted_at": sub.created_at,
            "reviewed_at": sub.updated_at,
            "bonus_efhc": (
                str(d8(sub.bonus_amount_efhc))
                if sub.bonus_amount_efhc is not None
                else None
            ),
            "moderator_global_id":
                f"{int(sub.moderator_global_id):010d}",
            "moderator_note": note,
            "task_id": int(sub.task_id),
            "global_id": f"{int(sub.global_id):010d}",
            "id": int(sub.id),
        }

    task = (
        await crud.read_task_for_moderation(db, int(sub.task_id))
    ).scalar_one_or_none()
    if not task:
        raise ValueError("task not found for submission")
    if task.total_limit is not None and int(
        task.performed_count
    ) >= int(task.total_limit):
        raise ValueError("task total limit reached")

    reward = d8(
        bonus_override_efhc
        if bonus_override_efhc is not None
        else task.bonus_efhc
    )
    idk = f"task_submission:{int(sub.id)}"
    if sub.global_id is None:
        raise RuntimeError("task submission global owner missing")

    task.performed_count = int(task.performed_count or 0) + 1
    res = await credit_user_bonus_from_bank_nocommit(
        db,
        global_id=int(sub.global_id),
        amount=reward,
        reason="task_bonus",
        idempotency_key=idk,
        meta={"task_id": int(task.id), "submission_id": int(sub.id)},
    )
    sub.status = "approved"
    sub.moderator_global_id = int(moderator_global_id)
    sub.bonus_amount_efhc = reward
    sub.paid = True
    sub.moderator_note = note
    sub.paid_tx_id = (
        int(res.created_log_id)
        if res.created_log_id is not None
        else None
    )

    await AdminLogger.write(
        db,
        actor_global_id=int(moderator_global_id),
        action=action,
        entity="task_submission",
        entity_id=int(sub.id),
        details=(
            f"task_id={int(task.id)}; amount={str(reward)}; "
            f"ledger_id={sub.paid_tx_id}; idempotency_key={idk}"
        ),
        required=True,
    )
    notification_id = await AdminNotifier.notify_generic(
        db,
        event=event,
        message=notification_message,
        payload_json=(
            f'{{"submission_id":{int(sub.id)},'
            f'"task_id":{int(task.id)},'
            f'"global_id":{int(sub.global_id)},'
            f'"paid_tx_id":{int(sub.paid_tx_id or 0)}}}'
        ),
        send_telegram=False,
    )
    await db.commit()

    await _notify_task_submission(
        db,
        global_id=int(sub.global_id),
        recipient_tg_id=(
            int(sub.tg_id) if sub.tg_id is not None else None
        ),
        approved=True,
        note=note,
    )
    try:
        await AdminNotifier.send_telegram_after_commit(
            notification_id=int(notification_id),
            event=event,
            message=notification_message,
        )
    except Exception:
        logger.warning(
            "task moderation Admin Telegram delivery failed",
            exc_info=True,
        )
    return {
        "ok": True,
        "status": "approved",
        "amount": str(reward),
        "proof_text": sub.proof_text,
        "proof_url": sub.proof_url,
        "submitted_at": sub.created_at,
        "reviewed_at": sub.updated_at,
        "bonus_efhc": str(reward),
        "moderator_global_id": f"{int(sub.moderator_global_id):010d}",
        "moderator_note": note,
        "task_id": int(sub.task_id),
        "global_id": int(sub.global_id),
        "id": int(sub.id),
    }


# ======================================================================
# Public (user) tasks API used by routes/tasks_routes.py
# Канон:
# - Денежные операции (начисление бонуса)
#   только через transactions_service.
# - Cursor pagination for lists.
# ======================================================================


from app.services import transactions_service  # noqa: E402


async def list_tasks_catalog(
    db: AsyncSession,
    *,
    after_id: int | None,
    limit: int,
) -> tuple[list[dict[str, Any]], int | None]:
    r = await crud.read_catalog_rows(db, after_id=after_id, limit=limit)
    rows = r.all()
    items = [
        {
            "id": int(row[0]),
            "code": str(row[1]),
            "title": str(row[2]),
            "description": (
                str(row[3]) if row[3] is not None else None
            ),
            "bonus_efhc": row[4],
            "kind": str(row[5]) if row[5] is not None else None,
            "meta": (
                {
                    k: v
                    for k, v in row[6].items()
                    if k != "partner_proof"
                }
                if str(row[5]) in PARTNER_KINDS
                and isinstance(row[6], dict)
                else row[6]
                if row[6] is not None
                else None
            ),
            "is_active": True,
        }
        for row in rows
        if str(row[5]) not in PARTNER_KINDS
        or partner_task_config(str(row[5]), row[6]) is not None
    ]
    next_after_id = int(rows[-1][0]) if rows else None
    return items, next_after_id


async def list_user_tasks(
    db: AsyncSession,
    *,
    global_id: int,
    after_id: int | None,
    limit: int,
    visit_context: AuthContext | None = None,
) -> tuple[list[dict[str, Any]], int | None]:
    (
        'Вернуть единый статус каждого задания для текущего '
        'пользователя.\n'
        '\n'
        '    Модерируемые задания используют ``task_submissions``. '
        'Автоматические\n'
        '    задания и рекламные награды используют '
        '``user_tasks_status``. Публичная\n'
        '    страница должна видеть оба контура после React Query '
        'refetch, иначе уже\n'
        '    оплаченное рекламное задание может снова выглядеть '
        'доступным.\n'
        '    '
    )
    utc_day = _now_utc().date()
    rows = await crud.read_user_task_rows(
        db,
        global_id=global_id,
        after_id=after_id,
        limit=limit,
        utc_day=utc_day,
    )
    items: list[dict[str, Any]] = []
    for row in rows:
        submission_status = (
            str(row.submission_status)
            if row.submission_status is not None
            else None
        )
        runtime_value = (
            str(row.runtime_status)
            if row.runtime_status is not None
            else None
        )
        paid = bool(row.paid)
        if paid:
            status = "claimed"
        elif submission_status is not None:
            status = submission_status
        elif runtime_value is not None:
            status = runtime_value
        else:
            status = "not_started"
        can_claim = (
            submission_status in ("approved", "auto_paid") and not paid
        )
        progress = None
        if row.task_kind == "watch_ad":
            progress = {
                "ad_daily_limit": ad_daily_limit(
                    task_ads_meta(
                        row.task_meta
                        if isinstance(row.task_meta, dict)
                        else None,
                    )
                ),
                "ad_daily_rewarded": int(row.ad_daily_rewarded),
                "ad_utc_date": utc_day.isoformat(),
            }
        elif (
            row.task_kind == "visit"
            and not paid
            and status in ("not_started", "available", "pending")
            and isinstance(visit_context, AuthContext)
            and visit_context.global_id.value == global_id
        ):
            # Existing read issues an expiring owner/session grant only.
            visit = issue_website_visit_attempt(
                visit_context,
                task_id=int(row.task_id),
                code=str(row.task_code),
                kind=str(row.task_kind),
                meta=row.task_meta,
                limit_per_user=int(row.limit_per_user),
                reward=row.bonus_efhc,
            )
            if visit is not None:
                progress = {"website_visit": visit}
        items.append(
            {
                "id": int(row.id) if row.id is not None else None,
                "task_id": int(row.task_id),
                "status": status,
                "progress": progress,
                "bonus_efhc": row.bonus_efhc,
                "can_claim": can_claim,
                "next_available_at": row.next_available_at,
            }
        )
    next_after_id = int(rows[-1].task_id) if rows else None
    return items, next_after_id


class _ClaimResult:
    def __init__(
        self,
        *,
        ok: bool,
        global_id: int,
        bonus_efhc: Decimal,
        user_bonus_balance: Decimal,
        user__main__balance: Decimal,
        detail: str | None = None,
    ):
        self.ok = ok
        self.global_id = global_id
        self.bonus_efhc = bonus_efhc
        self.user_bonus_balance = user_bonus_balance
        self.user__main__balance = user__main__balance
        self.detail = detail


async def _verify_telegram_task(
    *,
    owner: FinancialWriteOwner,
    task: Task,
) -> None:
    if owner.provider_tg_id is None:
        raise TasksError(
            "Telegram account is required",
            details={"reason": "telegram_identity_required"},
        )
    required = _configured_telegram_channels(task.meta)
    if not required:
        raise TasksError("Telegram task target is missing")
    # No user-provided Telegram subject, chat or proof is ever accepted
    # here.
    try:
        checks = await TelegramAPI().batch_is_user_subscribed(
            tg_id=owner.provider_tg_id,
            chats=required,
        )
    except Exception:
        # Telegram exceptions may include request details. Do not expose
        # them.
        raise TasksError(
            "Telegram verification unavailable",
            details={"reason": "telegram_verification_unavailable"},
        ) from None
    if len(checks) != len(required) or any(
        check.chat != chat or not check.subscribed
        for check, chat in zip(checks, required, strict=True)
    ):
        raise TasksError(
            "Telegram membership required",
            details={"reason": "telegram_membership_required"},
        )


async def _has_website_completion(
    db: AsyncSession, *, global_id: int, task_code: str
) -> bool:
    previous = (
        await crud.user_task_status_runtime(
            db,
            {
                **_task_owner_params(global_id=global_id),
                "code": task_code,
            },
        )
    ).fetchone()
    return bool(
        (
            previous
            and (
                previous[1] is not None
                or str(previous[0])
                in ("done", "completed", "claimed", "auto_paid")
            )
        )
        or await crud.has_task_bonus_history(
            db, global_id=global_id, task_code=task_code
        )
    )


async def record_website_visit_redirect(
    db: AsyncSession, *, ticket: str
) -> str:
    (
        'Record a nonfinancial submission only after the scoped POST '
        'redirect request.'
    )
    attempt = decode_website_visit_attempt(ticket)
    await require_website_visit_source(db, attempt)
    owner = await _resolve_task_write_owner(
        db, global_id=attempt.global_id
    )
    task = (
        await crud.read_task_for_moderation(db, attempt.task_id)
    ).scalar_one_or_none()
    if task is None or not task.active or task.limit_per_user != 1:
        raise website_visit_failure()
    if (
        task.total_limit is not None
        and task.performed_count >= task.total_limit
    ):
        raise website_visit_failure()
    target = website_visit_target(task.type, task.code, task.meta)
    if target is None or not attempt.matches(
        task_id=int(task.id),
        code=task.code,
        target=target,
        reward=task.bonus_efhc,
    ):
        raise website_visit_failure()
    if await _has_website_completion(
        db, global_id=owner.global_id, task_code=task.code
    ):
        raise website_visit_failure("website_already_completed")
    sub = await crud.read_owner_submission_for_update(
        db, task_id=attempt.task_id, global_id=owner.global_id
    )
    if sub is not None:
        if sub.paid:
            raise website_visit_failure("website_already_completed")
        # Never overwrite legacy/manual evidence or accept the same
        # redirect nonce twice.
        if (
            sub.status != "pending"
            or not str(sub.proof_text or "").startswith(
                VISIT_PROOF_PREFIX
            )
            or not attempt.newer_than(str(sub.proof_text))
        ):
            raise website_visit_failure()
        sub.proof_text = attempt.marker
        sub.proof_url = target
    else:
        await crud.create_submission(
            db,
            task_id=attempt.task_id,
            user_global_id=owner.global_id,
            proof_text=attempt.marker,
            proof_url=target,
        )
    await db.commit()
    return target


async def start_partner_task(
    db: AsyncSession, *, global_id: int, task_id: int
) -> dict[str, Any]:
    """Create a single pending owner attempt; no reward on launch."""
    owner = await _resolve_task_write_owner(db, global_id=global_id)
    if owner.provider_tg_id is None:
        raise partner_failure("partner_identity_required")
    task = (
        await crud.read_task_for_moderation(db, task_id)
    ).scalar_one_or_none()
    if (
        task is None
        or not task.active
        or task.limit_per_user != 1
        or task.bonus_efhc <= 0
    ):
        raise partner_failure()
    config = partner_task_config(task.type, task.meta)
    if config is None or (
        task.total_limit is not None
        and task.performed_count >= task.total_limit
    ):
        raise partner_failure()
    if await _has_website_completion(
        db, global_id=owner.global_id, task_code=task.code
    ):
        raise partner_failure("partner_already_completed")
    sub = await crud.read_owner_submission_for_update(
        db, task_id=task_id, global_id=owner.global_id
    )
    if sub is not None:
        if sub.paid:
            raise partner_failure("partner_already_completed")
        if sub.status != "pending" or not str(
            sub.proof_text or ""
        ).startswith(PARTNER_PROOF_PREFIX):
            raise partner_failure()
    else:
        sub = await crud.create_submission(
            db,
            task_id=task_id,
            user_global_id=owner.global_id,
            proof_text=None,
            proof_url=None,
        )
    fingerprint = config.fingerprint(
        task_id=task_id,
        code=task.code,
        kind=task.type,
        reward=task.bonus_efhc,
    )
    token, attempt = new_partner_attempt(
        int(sub.id),
        fingerprint,
        str(owner.provider_tg_id),
    )
    sub.proof_text = attempt.marker()
    sub.proof_url = config.target
    await db.commit()
    return {
        "launch_url": config.launch(token),
        "expires_at": attempt.expires_at,
    }


async def confirm_partner_task(
    db: AsyncSession,
    *,
    token: str,
    partner_id: str,
    event: str,
    timestamp: int,
    telegram_subject: str,
    signature: str,
) -> dict[str, Any]:
    (
        'A verified callback authorizes exactly one reward for the '
        'stored owner.'
    )
    submission_id = attempt_submission_id(token)
    subject = await crud.read_partner_attempt_owner(db, submission_id)
    if (
        subject is None
        or not subject.active
        or subject.limit_per_user != 1
        or subject.bonus_efhc <= 0
    ):
        raise partner_failure()
    # Reject random/foreign callbacks after one indexed read, before any
    # owner or financial lock. Revalidate all immutable facts under
    # lock.
    preflight = partner_task_config(subject.type, subject.meta)
    if preflight is None or subject.proof_url != preflight.target:
        raise partner_failure()
    preflight_hash = preflight.fingerprint(
        task_id=int(subject.task_id),
        code=subject.code,
        kind=subject.type,
        reward=subject.bonus_efhc,
    )
    read_partner_attempt(subject.proof_text).validate(
        token,
        timestamp=timestamp,
        config_hash=preflight_hash,
        telegram_subject=telegram_subject,
    )
    signature_hash = verify_partner_signature(
        preflight,
        token=token,
        partner_id=partner_id,
        event=event,
        timestamp=timestamp,
        telegram_subject=telegram_subject,
        signature=signature,
    )
    owner = await _resolve_task_write_owner(
        db,
        global_id=int(subject.global_id),
    )
    # The callback subject is evidence only; it never selects the owner.
    if (
        owner.provider_tg_id is None
        or str(owner.provider_tg_id) != telegram_subject
    ):
        raise partner_failure()
    task = (
        await crud.read_task_for_moderation(db, int(subject.task_id))
    ).scalar_one_or_none()
    if (
        task is None
        or not task.active
        or task.limit_per_user != 1
        or task.bonus_efhc <= 0
    ):
        raise partner_failure()
    config = partner_task_config(task.type, task.meta)
    if config is None:
        raise partner_failure()
    sub = await crud.read_owner_submission_for_update(
        db, task_id=int(task.id), global_id=owner.global_id
    )
    if (
        sub is None
        or int(sub.id) != submission_id
        or sub.proof_url != config.target
    ):
        raise partner_failure()
    attempt = read_partner_attempt(sub.proof_text)
    fingerprint = config.fingerprint(
        task_id=int(task.id),
        code=task.code,
        kind=task.type,
        reward=task.bonus_efhc,
    )
    attempt.validate(
        token,
        timestamp=timestamp,
        config_hash=fingerprint,
        telegram_subject=telegram_subject,
    )
    if fingerprint != preflight_hash:
        raise partner_failure()
    if sub.paid:
        if attempt.verified_signature_hash != signature_hash:
            raise partner_failure()
        return {"ok": True, "detail": "already_paid"}
    if (
        sub.status != "pending"
        or attempt.verified_signature_hash is not None
    ):
        raise partner_failure()
    if await _has_website_completion(
        db, global_id=owner.global_id, task_code=task.code
    ):
        raise partner_failure("partner_already_completed")
    if (
        task.total_limit is not None
        and task.performed_count >= task.total_limit
    ):
        raise partner_failure()
    reward = d8(task.bonus_efhc)
    tx = await credit_user_bonus_from_bank_nocommit(
        db,
        global_id=owner.global_id,
        amount=reward,
        idempotency_key=f"task-claim:G{owner.global_id:010d}:{int(task.id)}",
        reason=f"task_bonus:{task.code}",
        meta={
            "task_id": int(task.id),
            "task_code": task.code,
            "submission_id": submission_id,
        },
    )
    sub.proof_text = replace(
        attempt, verified_signature_hash=signature_hash
    ).marker()
    sub.status = "approved"
    sub.bonus_amount_efhc = reward
    sub.paid = True
    sub.paid_tx_id = (
        int(tx.created_log_id)
        if tx.created_log_id is not None
        else None
    )
    task.performed_count += 1
    await db.commit()
    return {"ok": True, "detail": "ok"}


async def claim_task_bonus(
    db: AsyncSession,
    *,
    global_id: int,
    task_id: int,
    idempotency_key: str,
    website_ticket: str | None = None,
    visit_context: AuthContext | None = None,
) -> _ClaimResult:
    """Идемпотентно выдать approved task bonus canonical owner."""

    owner = await _resolve_task_write_owner(
        db,
        global_id=global_id,
    )
    task = await crud.get_task_identity_map(db, int(task_id))
    if not task or not bool(task.active):
        raise NotFoundError(
            "Task not found", details={"task_id": int(task_id)}
        )

    telegram_task = getattr(task, "type", None) == "join_channel"
    website_task = getattr(task, "type", None) == "visit"
    visit_attempt = None
    if website_ticket is not None:
        if not website_task or not isinstance(
            visit_context, AuthContext
        ):
            raise website_visit_failure()
        visit_attempt = decode_website_visit_attempt(website_ticket)
        if (
            visit_attempt.global_id != owner.global_id
            or visit_attempt.task_id != int(task_id)
            or visit_context.global_id.value != owner.global_id
            or visit_context.provider is not visit_attempt.provider
            or visit_context.session_id != str(visit_attempt.session_id)
        ):
            raise website_visit_failure()
    if telegram_task:
        try:
            audience = _telegram_task_audience(task.meta)
        except ValueError:
            raise NotFoundError(
                "Task not found", details={"task_id": int(task_id)}
            ) from None
        if (
            audience
            and await read_synced_notification_language(
                db, global_id=owner.global_id
            )
            not in audience
        ):
            raise NotFoundError(
                "Task not found", details={"task_id": int(task_id)}
            )

    sub = await crud.read_owner_submission_for_update(
        db, task_id=task_id, global_id=int(owner.global_id)
    )
    verified_membership = False
    if telegram_task and not sub:
        # Preserve historical one-time rewards; the old runtime used a
        # separate
        # status journal, and must not acquire a second submission
        # reward.
        previous = (
            await crud.user_task_status_runtime(
                db,
                {
                    **_task_owner_params(global_id=owner.global_id),
                    "code": task.code,
                },
            )
        ).fetchone()
        if previous and previous[1] is not None:
            raise TasksError(
                "Task already completed",
                details={"reason": "telegram_already_completed"},
            )
        await _verify_telegram_task(owner=owner, task=task)
        verified_membership = True
        # Serialize cap/performed_count against other approvals; re-read
        # so an
        # admin edit while Telegram was responding cannot change the
        # verified target.
        expected_meta = task.meta
        expected_reward = task.bonus_efhc
        locked_task = (
            await crud.read_task_for_moderation(db, int(task_id))
        ).scalar_one_or_none()
        if locked_task is None:
            raise NotFoundError("Task not found")
        await crud.refresh_admin_task(db, locked_task)
        if (
            not locked_task.active
            or locked_task.type != "join_channel"
            or locked_task.meta != expected_meta
            or locked_task.bonus_efhc != expected_reward
        ):
            raise TasksError("Task changed during verification")
        if (
            locked_task.total_limit is not None
            and locked_task.performed_count >= locked_task.total_limit
        ):
            raise TasksError("Task total limit reached")
        task = locked_task
        sub = await crud.create_submission(
            db,
            task_id=task_id,
            user_global_id=owner.global_id,
            proof_text="telegram_membership_verified",
            proof_url=None,
        )
        sub.status = "approved"
        sub.bonus_amount_efhc = task.bonus_efhc
        task.performed_count += 1
    if website_task and not sub:
        if await _has_website_completion(
            db, global_id=owner.global_id, task_code=task.code
        ):
            raise website_visit_failure("website_already_completed")
        raise website_visit_failure()
    if not sub:
        raise TasksError(
            "Task not submitted",
            details={
                "task_id": int(task_id),
                "global_id": int(owner.global_id),
            },
        )

    if bool(sub.paid):
        (
            main_balance,
            bonus_balance,
        ) = await transactions_service.get_user_balances_snapshot(
            db, global_id=owner.global_id
        )
        return _ClaimResult(
            ok=True,
            global_id=owner.global_id,
            bonus_efhc=Decimal(str(sub.bonus_amount_efhc)),
            user_bonus_balance=bonus_balance,
            user__main__balance=main_balance,
            detail="already_paid",
        )

    if getattr(task, "type", None) in PARTNER_KINDS:
        # Partner actions cannot be self-certified, even with old
        # pending submissions.
        raise partner_failure()

    if telegram_task and not verified_membership:
        # Older approved-but-unpaid submissions are not proof of
        # membership.
        await _verify_telegram_task(owner=owner, task=task)

    if (
        website_task
        and visit_attempt is not None
        and not str(sub.proof_text or "").startswith(VISIT_PROOF_PREFIX)
    ):
        raise website_visit_failure()
    if website_task and str(sub.proof_text or "").startswith(
        VISIT_PROOF_PREFIX
    ):
        # A redirect POST is a server-observed navigation, NOT website
        # viewing.
        # Require the original authenticated attempt and exact stored
        # proof.
        if (
            visit_attempt is None
            or sub.status != "pending"
            or sub.proof_text != visit_attempt.marker
        ):
            raise website_visit_failure()
        if await _has_website_completion(
            db, global_id=owner.global_id, task_code=task.code
        ):
            raise website_visit_failure("website_already_completed")
        locked_task = (
            await crud.read_task_for_moderation(db, int(task_id))
        ).scalar_one_or_none()
        if locked_task is None:
            raise website_visit_failure()
        await crud.refresh_admin_task(db, locked_task)
        target = website_visit_target(
            locked_task.type, locked_task.code, locked_task.meta
        )
        if (
            not locked_task.active
            or locked_task.limit_per_user != 1
            or target is None
            or target != sub.proof_url
            or not visit_attempt.matches(
                task_id=int(task_id),
                code=locked_task.code,
                target=target,
                reward=locked_task.bonus_efhc,
            )
            or (
                locked_task.total_limit is not None
                and locked_task.performed_count
                >= locked_task.total_limit
            )
        ):
            raise website_visit_failure()
        task = locked_task
        sub.status = "approved"
        sub.bonus_amount_efhc = task.bonus_efhc
        task.performed_count += 1

    if str(sub.status) not in ("approved", "auto_paid"):
        raise TasksError(
            "Submission is not approved",
            details={
                "task_id": int(task_id),
                "global_id": int(owner.global_id),
            },
        )

    reward = d8(
        sub.bonus_amount_efhc
        if sub.bonus_amount_efhc is not None
        else task.bonus_efhc
    )
    if reward <= Decimal("0"):
        raise ValidationError(
            "No bonus for this task", details={"task_id": int(task_id)}
        )

    reward_meta: dict[str, Any] = {
        "task_id": int(task_id),
        "submission_id": int(sub.id),
    }
    if telegram_task or (website_task and visit_attempt is not None):
        reward_meta = {**reward_meta, "task_code": task.code}
    tx = (
        await transactions_service.credit_user_bonus_from_bank_nocommit(
            db,
            global_id=owner.global_id,
            amount=reward,
            idempotency_key=str(idempotency_key),
            reason=f"task_bonus:{task.code}"
            if telegram_task
            or (website_task and visit_attempt is not None)
            else "task_bonus",
            meta=reward_meta,
        )
    )
    sub.paid = True
    sub.paid_tx_id = (
        int(tx.created_log_id)
        if tx.created_log_id is not None
        else None
    )
    sub.bonus_amount_efhc = reward
    await db.commit()

    (
        main_balance,
        bonus_balance,
    ) = await transactions_service.get_user_balances_snapshot(
        db, global_id=owner.global_id
    )
    return _ClaimResult(
        ok=True,
        global_id=owner.global_id,
        bonus_efhc=reward,
        user_bonus_balance=bonus_balance,
        user__main__balance=main_balance,
        detail="ok",
    )
