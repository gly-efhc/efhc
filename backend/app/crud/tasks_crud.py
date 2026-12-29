# backend/app/crud/tasks_crud.py
# ======================================================================
# Назначение кода:
# CRUD-слой БД для модуля «Задания» (tasks) и «Отправки выполнения»
# (task_submissions).
# Даёт безопасные операции создания/чтения/обновления/списков с
# курсорной
# пагинацией,
# индикаторы выполнения и утилиты для сервисного слоя (лимиты, поиск
# дублей).
#
# Канон/инварианты (важно):
# • Денежных операций здесь НЕТ. Любые выплаты EFHC — только через
# единый
# банковский сервис.
# • Идемпотентность выплат/денег обеспечивается на уровне
# services/tasks_service.py.
# • Списки ТОЛЬКО с курсорной пагинацией (без OFFSET) по (id ASC) —
# масштабируемо и устойчиво.
#
# ИИ-защита/надёжность:
# • Любые IntegrityError (например, попытка создать дубликат)
# трансформируются
# в понятные ValueError.
# • Методы поиска/листинга не «падают» на пустых результатах —
# возвращают
# корректные типы.
# • CRUD остаётся тонким и детерминированным: сложная логика и ретраи —
# в
# сервисе.
#
# Запреты:
# • Нельзя изменять балансы, начислять/списывать EFHC — только факты
# заданий и
# отправок.
# • Никакого P2P, никаких дневных ставок — логика выплат вне этого слоя.
# ======================================================================

from __future__ import annotations

from datetime import date
from typing import Any

import sqlalchemy as sa
from app.core.logging_core import get_logger
from app.deps import (
    decode_cursor,
    encode_cursor,
)

# единые курсоры (id, tie)
from app.models.ads_models import AdDailyCounter
from app.models.notification_models import UserNotificationPreference
from app.models.tasks_models import (
    Task,
    TaskBonusLog,
    TaskCompleteLock,
    TaskSubmission,
    UserTaskStatus,
)
from sqlalchemy import Select, and_, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

logger = get_logger(__name__)


# ======================================================================
# ВНУТРЕННИЕ УТИЛИТЫ (минимум и без «магии»)
# ======================================================================


def _apply_task_filters(
    q: Select,
    *,
    active: bool | None,
    qtext: str | None,
) -> Select:
    """Фильтры задач: active и поиск по title/description."""
    conds = []
    if active is not None:
        conds.append(Task.active == active)
    if qtext:
        like = f"%{qtext.strip()}%"
        title_like = func.lower(Task.title).like(func.lower(like))
        desc_like = func.lower(Task.description).like(func.lower(like))
        conds.append(title_like | desc_like)
    if conds:
        q = q.where(and_(*conds))
    return q


def _apply_submission_filters(
    q: Select,
    *,
    task_id: int | None,
    user_global_id: int | None,
    status: str | None,
) -> Select:
    """Фильтры отправок: task_id/user_global_id/status."""
    conds = []
    if task_id is not None:
        conds.append(TaskSubmission.task_id == task_id)
    if user_global_id is not None:
        conds.append(TaskSubmission.global_id == user_global_id)
    if status is not None:
        conds.append(TaskSubmission.status == status)
    if conds:
        q = q.where(and_(*conds))
    return q


# ======================================================================
# TASKS — создание/чтение/изменение/удаление
# ======================================================================


async def create_task(db: AsyncSession, data: dict) -> Task:
    """
    Создать задачу.
    Исключения:
      • ValueError — при нарушении ограничений уникальности.
        Или валидации (перевод из IntegrityError).
    """
    obj = Task(**data)
    try:
        async with db.begin_nested():
            db.add(obj)
            await db.flush()
    except IntegrityError as e:
        raise ValueError(
            "Task create failed: integrity violation"
        ) from e
    return obj


async def update_task(
    db: AsyncSession,
    task_id: int,
    data: dict,
) -> Task | None:
    """
    Обновить существующую задачу.
    Возвращает объект или None, если не найден.
    """
    res = await db.execute(select(Task).where(Task.id == task_id))
    obj: Task | None = res.scalar_one_or_none()
    if not obj:
        return None

    try:
        async with db.begin_nested():
            for k, v in data.items():
                setattr(obj, k, v)
            await db.flush()
    except IntegrityError as e:
        raise ValueError(
            "Task update failed: integrity violation"
        ) from e
    return obj


async def delete_task(
    db: AsyncSession,
    task_id: int,
    *,
    safe: bool = True,
) -> bool:
    """
    Удалить задачу.
    Если safe=True — не удаляем, когда есть связанные отправки.
    Минимальная защита от потери истории.
    Возвращает True если что-то удалено.
    """
    if safe:
        # Быстрая проверка связей
        q = select(func.count(TaskSubmission.id)).where(
            TaskSubmission.task_id == task_id
        )
        cnt = (await db.execute(q)).scalar_one()
        if cnt and int(cnt) > 0:
            raise ValueError(
                "Cannot delete task with submissions (safe mode)."
            )

    res = await db.execute(
        delete(Task).where(Task.id == task_id).returning(Task.id)
    )
    return res.scalar_one_or_none() is not None


async def get_task(db: AsyncSession, task_id: int) -> Task | None:
    """Получить задачу по id или None."""
    res = await db.execute(select(Task).where(Task.id == task_id))
    return res.scalar_one_or_none()


async def get_task_by_code(
    db: AsyncSession,
    code: str,
) -> Task | None:
    """Получить задачу по уникальному коду или None."""
    res = await db.execute(select(Task).where(Task.code == code))
    return res.scalar_one_or_none()


# ======================================================================
# TASKS — курсорная пагинация списков
# ======================================================================


async def list_tasks_cursor(
    db: AsyncSession,
    *,
    active: bool | None = None,
    qtext: str | None = None,
    limit: int = 50,
    next_cursor: str | None = None,
) -> tuple[list[Task], str | None]:
    """
    Вернуть порцию задач курсором по (id ASC). Без OFFSET.
    Возвращает (items, next_cursor).
    next_cursor=None, если дальше нет данных.
    """
    limit = max(1, min(int(limit), 200))

    after_id: int | None = None
    if next_cursor:
        payload = decode_cursor(next_cursor)
        raw = payload.get("after_id")
        after_id = int(raw) if raw is not None else None

    stmt: Select = select(Task)
    stmt = _apply_task_filters(
        stmt,
        active=active,
        qtext=qtext,
    )

    if after_id is not None:
        stmt = stmt.where(Task.id > after_id)

    stmt = stmt.order_by(Task.id.asc()).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()

    nxt = None
    if rows and len(rows) == limit:
        nxt = encode_cursor({"after_id": int(rows[-1].id)})
    return list(rows), nxt


# Утилита для админских панелей (агрегатная статистика)
async def count_tasks_total_and_active(
    db: AsyncSession,
) -> tuple[int, int]:
    """Вернуть (total, active) по задачам."""
    q_total = select(func.count(Task.id))
    total = (await db.execute(q_total)).scalar_one() or 0
    q_active = select(func.count(Task.id)).where(Task.active.is_(True))
    active = (await db.execute(q_active)).scalar_one() or 0
    return int(total), int(active)


# ======================================================================
# TASKS — счётчик «выполнено»
# ======================================================================


async def increment_task_performed(
    db: AsyncSession,
    task_id: int,
    delta: int = 1,
) -> None:
    """
    Инкрементировать поле performed_count у задачи.
    Вызов безопасен из сервисного слоя.
    После успешной модерации (CLAIMED).
    """
    await db.execute(
        update(Task)
        .where(Task.id == task_id)
        .values(performed_count=Task.performed_count + int(delta))
    )


# ======================================================================
# SUBMISSIONS — создание/чтение/обновление статуса
# ======================================================================


async def create_submission(
    db: AsyncSession,
    *,
    task_id: int,
    user_global_id: int,
    proof_text: str | None,
    proof_url: str | None,
) -> TaskSubmission:
    """
    Создать отправку выполнения.
    Начальный статус — 'pending'. Денежных побочных эффектов НЕТ.
    """
    obj = TaskSubmission(
        task_id=int(task_id),
        global_id=int(user_global_id),
        proof_text=proof_text,
        proof_url=proof_url,
        status="pending",
    )
    try:
        async with db.begin_nested():
            db.add(obj)
            await db.flush()
    except IntegrityError as e:
        # Expected conflict откатывает только savepoint, не root
        # transaction.
        raise ValueError(
            "Submission create failed: possibly duplicate for this"
            " task/user"
        ) from e
    return obj


async def get_submission(
    db: AsyncSession,
    submission_id: int,
) -> TaskSubmission | None:
    """Получить отправку по id или None."""
    res = await db.execute(
        select(TaskSubmission).where(TaskSubmission.id == submission_id)
    )
    return res.scalar_one_or_none()


async def get_submission_by_task_user(
    db: AsyncSession,
    *,
    task_id: int,
    user_global_id: int,
) -> TaskSubmission | None:
    """Вернуть отправку по canonical owner.

    Ключ поиска: ``task_id + user_global_id``.
    """
    res = await db.execute(
        select(TaskSubmission)
        .where(TaskSubmission.task_id == int(task_id))
        .where(TaskSubmission.global_id == int(user_global_id))
        .order_by(TaskSubmission.id.asc())
        .limit(1)
    )
    return res.scalar_one_or_none()


async def set_submission_status(
    db: AsyncSession,
    *,
    submission_id: int,
    status: str,
    # Decimal|None — сумма фиксируется сервисом при approve
    bonus_amount_efhc,
    paid: bool,
    paid_tx_id: int | None,
    moderator_global_id: int | None,
) -> TaskSubmission | None:
    """
    Универсальный апдейт статуса отправки.
    Сервис может переводить:
    pending→claiming→claimed или pending→rejected.
    Денежных операций тут нет — только фиксация фактов (paid, tx_id).
    """
    obj = await get_submission(db, submission_id)
    if not obj:
        return None

    obj.status = str(status)
    obj.bonus_amount_efhc = bonus_amount_efhc
    obj.paid = bool(paid)
    obj.paid_tx_id = paid_tx_id
    obj.moderator_global_id = moderator_global_id

    await db.flush()
    return obj


# ======================================================================
# SUBMISSIONS — курсорные списки
# ======================================================================


async def list_submissions_cursor(
    db: AsyncSession,
    *,
    task_id: int | None = None,
    user_global_id: int | None = None,
    status: str | None = None,
    limit: int = 50,
    next_cursor: str | None = None,
) -> tuple[list[TaskSubmission], str | None]:
    """
    Вернуть порцию отправок с курсорной пагинацией по (id ASC).
    """
    limit = max(1, min(int(limit), 200))

    after_id: int | None = None
    if next_cursor:
        payload = decode_cursor(next_cursor)
        raw = payload.get("after_id")
        after_id = int(raw) if raw is not None else None

    stmt: Select = select(TaskSubmission)
    stmt = _apply_submission_filters(
        stmt,
        task_id=task_id,
        user_global_id=user_global_id,
        status=status,
    )
    if after_id is not None:
        stmt = stmt.where(TaskSubmission.id > after_id)
    stmt = stmt.order_by(TaskSubmission.id.asc()).limit(limit)

    rows = (await db.execute(stmt)).scalars().all()
    nxt = None
    if rows and len(rows) == limit:
        nxt = encode_cursor({"after_id": int(rows[-1].id)})
    return list(rows), nxt


# ======================================================================
# SUBMISSIONS — утилиты для лимитов
# ======================================================================


async def count_user_submissions_for_task(
    db: AsyncSession,
    *,
    task_id: int,
    user_global_id: int,
) -> int:
    """
    Сколько раз пользователь уже отправлял выполнение по задаче.
    Полезно для контроля limit_per_user на уровне сервиса.
    """
    val = (
        await db.execute(
            select(func.count(TaskSubmission.id))
            .where(TaskSubmission.task_id == int(task_id))
            .where(TaskSubmission.global_id == int(user_global_id))
        )
    ).scalar_one()
    return int(val or 0)


async def count_total_submissions_for_task(
    db: AsyncSession,
    *,
    task_id: int,
) -> int:
    """
    Сколько отправок уже есть по задаче.
    Для контроля total_limit на уровне сервиса.
    """
    q = select(func.count(TaskSubmission.id)).where(
        TaskSubmission.task_id == int(task_id)
    )
    val = (await db.execute(q)).scalar_one()
    return int(val or 0)


# ======================================================================
# Пояснения (для разработчиков/ревью):
# • CRUD сознательно «тонкий»: без бизнес-логики выплат/лимитов — это
# делает
# tasks_service.
# • Все листинги используют курсор по id ASC
# (encode_cursor/decode_cursor из
# deps.py).
# • set_submission_status — универсальный апдейт, безопасно меняет
# только поля
# отправки.
# • Везде, где может произойти IntegrityError, возвращаем ValueError с
# понятным
# текстом.
# • Сервисные операции (CLAIMING→CLAIMED, выплаты EFHC через банк)
# строятся
# поверх этих примитивов.
# ======================================================================

# Runtime persistence primitives. Services own policy and transactions.

_SQL_LIST_TASKS = text(
    """
            SELECT
        code AS task_code,
        title,
        description,
        bonus_efhc,
        CASE WHEN limit_per_user > 1 THEN TRUE ELSE FALSE END
            AS is_repeatable,
        active AS is_active,
        0 AS cooldown_sec,
        type,
        NULL::text AS icon,
        COALESCE(meta::jsonb, '{}'::jsonb) AS meta
      FROM efhc_core.tasks
     WHERE active = TRUE
       AND (
            CAST(:after_code AS TEXT) IS NULL
            OR code > CAST(:after_code AS TEXT)
       )
     ORDER BY code ASC
     LIMIT :lim
    """
)

_SQL_USER_TASK_STATUS = text(
    """
    SELECT status, last_completed_at, next_available_at
      FROM efhc_core.user_tasks_status
     WHERE task_code = :code
       AND global_id = :global_id
     LIMIT 1
    """
)

_SQL_USER_TASK_STATUSES = text(
    """
    SELECT task_code, status, last_completed_at, next_available_at
      FROM efhc_core.user_tasks_status
     WHERE global_id = :global_id
       AND task_code = ANY(CAST(:codes AS TEXT[]))
    """
)

_SQL_UPDATE_USER_TASK_STATUS = text(
    """
    UPDATE efhc_core.user_tasks_status
       SET status = :status,
           last_completed_at = :lca,
           next_available_at = :naa
     WHERE task_code = :code
       AND global_id = :global_id
    RETURNING id
    """
)

_SQL_INSERT_USER_TASK_STATUS = text(
    """
    INSERT INTO efhc_core.user_tasks_status
      (global_id, task_code, status, last_completed_at,
       next_available_at)
    VALUES (:global_id, :code, :status, :lca, :naa)
    ON CONFLICT (global_id, task_code) DO UPDATE
       SET status = EXCLUDED.status,
           last_completed_at = EXCLUDED.last_completed_at,
           next_available_at = EXCLUDED.next_available_at
    """
)

_SQL_INSERT_REWARD_LOG = text(
    """
    INSERT INTO efhc_core.task_bonus_log
      (global_id, ts, task_code, amount_bonus_efhc, idempotency_key)
    VALUES (:global_id, NOW(), :code, :amt, :idk)
    ON CONFLICT (idempotency_key) DO NOTHING
    """
)

_SQL_SELECT_REWARD_LOG_BY_IDK = text(
    """
    SELECT id, ts, task_code, amount_bonus_efhc, idempotency_key
      FROM efhc_core.task_bonus_log
     WHERE idempotency_key = :idk
     LIMIT 1
    """
)

_SQL_LIST_REWARD_LOG = text(
    """
    SELECT id, ts, task_code, amount_bonus_efhc, idempotency_key
      FROM efhc_core.task_bonus_log
     WHERE global_id = :global_id
       AND (
            CAST(:after_id AS BIGINT) IS NULL
            OR id < CAST(:after_id AS BIGINT)
       )
     ORDER BY id DESC
     LIMIT :lim
    """
)

_SQL_SUM_REWARD_LOG = text(
    """
    SELECT COALESCE(SUM(amount), 0)
      FROM efhc_core.efhc_transfers_log
     WHERE global_id = :global_id
       AND system_entity IS NULL
       AND direction = 'credit'
       AND balance_type = 'bonus'
       AND (reason = 'task_bonus' OR reason LIKE 'task_bonus:%')
    """
)

_SQL_LOCK_UPSERT = text(
    """
    INSERT INTO efhc_core.task_complete_lock
      (idempotency_key, global_id, task_code, created_at,
       updated_at, credited)
    VALUES (:idk, :global_id, :code, NOW(), NOW(), FALSE)
    ON CONFLICT (idempotency_key) DO UPDATE
       SET global_id = COALESCE(
               efhc_core.task_complete_lock.global_id,
               EXCLUDED.global_id
           ),
           updated_at = NOW()
    """
)

_SQL_LOCK_SELECT_FOR_UPDATE = text(
    """
    SELECT id, task_code, credited
      FROM efhc_core.task_complete_lock
     WHERE idempotency_key = :idk
     FOR UPDATE
    """
)

_SQL_LOCK_SET_CREDITED = text(
    """
            UPDATE efhc_core.task_complete_lock
       SET credited = TRUE, updated_at = NOW()
     WHERE idempotency_key = :idk
    """
)

_SQL_GET_TASK = text(
    """
            SELECT
        code AS task_code,
        title,
        description,
        bonus_efhc,
        CASE WHEN limit_per_user > 1 THEN TRUE ELSE FALSE END
            AS is_repeatable,
        active AS is_active,
        0 AS cooldown_sec,
        type,
        NULL::text AS icon,
        COALESCE(meta::jsonb, '{}'::jsonb) AS meta
      FROM efhc_core.tasks
     WHERE code = :code
     LIMIT 1
    """
)


async def list_tasks_runtime(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(_SQL_LIST_TASKS, params)


async def user_task_status_runtime(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_SQL_USER_TASK_STATUS, params)


async def user_task_statuses_runtime(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_SQL_USER_TASK_STATUSES, params)


async def update_user_task_status_runtime(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_SQL_UPDATE_USER_TASK_STATUS, params)


async def insert_user_task_status_runtime(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_SQL_INSERT_USER_TASK_STATUS, params)


async def insert_reward_log_runtime(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_SQL_INSERT_REWARD_LOG, params)


async def select_reward_log_by_idk_runtime(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_SQL_SELECT_REWARD_LOG_BY_IDK, params)


async def list_reward_log_runtime(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_SQL_LIST_REWARD_LOG, params)


async def sum_reward_log_runtime(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_SQL_SUM_REWARD_LOG, params)


async def lock_upsert_runtime(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(_SQL_LOCK_UPSERT, params)


async def lock_select_for_update_runtime(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_SQL_LOCK_SELECT_FOR_UPDATE, params)


async def lock_set_credited_runtime(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_SQL_LOCK_SET_CREDITED, params)


async def get_task_runtime(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(_SQL_GET_TASK, params)


async def read_task_history_blockers(
    db: AsyncSession, *, task_id: int, task_code: str
) -> dict[str, int]:
    checks = {
        "submissions": select(func.count(TaskSubmission.id)).where(
            TaskSubmission.task_id == int(task_id)
        ),
        "user_status": select(
            func.count(UserTaskStatus.global_id)
        ).where(UserTaskStatus.task_code == str(task_code)),
        "bonus_log": select(func.count(TaskBonusLog.id)).where(
            TaskBonusLog.task_code == str(task_code)
        ),
        "complete_locks": select(func.count(TaskCompleteLock.id)).where(
            TaskCompleteLock.task_code == str(task_code)
        ),
    }
    result: dict[str, int] = {}
    for key, stmt in checks.items():
        result[key] = int((await db.execute(stmt)).scalar_one() or 0)
    return result


async def read_admin_task(db: AsyncSession, task_id: int):
    stmt = select(Task).where(Task.id == int(task_id)).limit(1)
    return (await db.execute(stmt)).scalar_one_or_none()


async def read_admin_tasks(
    db: AsyncSession,
    *,
    lim: int,
    after_id: int | None,
    q: str | None,
    active: bool | None,
):
    stmt = select(Task).order_by(Task.id.desc()).limit(lim)
    if after_id is not None:
        stmt = stmt.where(Task.id < after_id)
    if q:
        qq = f"%{q.strip()}%"
        stmt = stmt.where(Task.title.ilike(qq) | Task.code.ilike(qq))
    if active is not None:
        stmt = stmt.where(Task.active.is_(bool(active)))

    return (await db.execute(stmt)).scalars().all()


async def read_admin_task_for_update(db: AsyncSession, task_id: int):
    stmt = select(Task).where(Task.id == int(task_id)).with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


async def read_admin_submissions(
    db: AsyncSession,
    *,
    lim: int,
    after_id: int | None,
    task_id: int | None,
    status: str | None,
):
    stmt = (
        select(TaskSubmission)
        .order_by(TaskSubmission.id.desc())
        .limit(lim)
    )
    if after_id is not None:
        stmt = stmt.where(TaskSubmission.id < after_id)
    if task_id is not None:
        stmt = stmt.where(TaskSubmission.task_id == int(task_id))
    if status:
        stmt = stmt.where(TaskSubmission.status == str(status))
    return (await db.execute(stmt)).scalars().all()


async def read_submission_for_moderation(
    db: AsyncSession, submission_id: int
):
    stmt = (
        select(TaskSubmission)
        .where(TaskSubmission.id == int(submission_id))
        .with_for_update()
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def read_catalog_rows(
    db: AsyncSession, *, after_id: int | None, limit: int
):
    q = (
        select(
            Task.id,
            Task.code,
            Task.title,
            Task.description,
            Task.bonus_efhc,
            Task.type,
            Task.meta,
        )
        .where(Task.active.is_(True))
        .order_by(Task.id.asc())
        .limit(int(limit))
    )
    if after_id is not None:
        q = q.where(Task.id > int(after_id))

    return await db.execute(q)


async def read_user_task_rows(
    db: AsyncSession,
    *,
    global_id: int,
    after_id: int | None,
    limit: int,
    utc_day: date,
):
    sub = aliased(TaskSubmission)
    runtime_status = aliased(UserTaskStatus)
    submission_owner = sub.global_id == int(global_id)
    status_owner = runtime_status.global_id == int(global_id)

    q = (
        select(
            Task.id.label("task_id"),
            Task.bonus_efhc.label("bonus_efhc"),
            Task.type.label("task_kind"),
            Task.code.label("task_code"),
            Task.limit_per_user.label("limit_per_user"),
            Task.meta.label("task_meta"),
            func.coalesce(AdDailyCounter.successful_views, 0).label(
                "ad_daily_rewarded"
            ),
            sub.id.label("id"),
            sub.status.label("submission_status"),
            func.coalesce(sub.paid, sa.false()).label("paid"),
            runtime_status.status.label("runtime_status"),
            runtime_status.next_available_at.label("next_available_at"),
        )
        .select_from(Task)
        .outerjoin(
            sub,
            sa.and_(
                sub.task_id == Task.id,
                submission_owner,
            ),
        )
        .outerjoin(
            runtime_status,
            sa.and_(
                runtime_status.task_code == Task.code,
                status_owner,
            ),
        )
        .outerjoin(
            AdDailyCounter,
            sa.and_(
                Task.type == "watch_ad",
                AdDailyCounter.task_code == Task.code,
                AdDailyCounter.global_id == int(global_id),
                AdDailyCounter.utc_date == utc_day,
            ),
        )
        .where(
            Task.active.is_(True),
            sa.or_(
                Task.type != "join_channel",
                sa.and_(
                    sa.func.coalesce(
                        sa.cast(Task.meta, JSONB).op("?")(
                            "audience_languages"
                        ),
                        sa.false(),
                    ).is_(False),
                    Task.meta["audience_language"]
                    .as_string()
                    .is_(None),
                ),
                sa.and_(
                    Task.meta["audience_language"]
                    .as_string()
                    .is_(None),
                    sa.cast(Task.meta["audience_languages"], JSONB)
                    == func.jsonb_build_array(),
                ),
                sa.exists().where(
                    UserNotificationPreference.global_id
                    == int(global_id),
                    sa.or_(
                        sa.and_(
                            sa.func.coalesce(
                                sa.cast(Task.meta, JSONB).op("?")(
                                    "audience_languages"
                                ),
                                sa.false(),
                            ).is_(False),
                            UserNotificationPreference.language
                            == Task.meta[
                                "audience_language"
                            ].as_string(),
                        ),
                        sa.and_(
                            Task.meta["audience_language"]
                            .as_string()
                            .is_(None),
                            UserNotificationPreference.language.is_not(
                                None
                            ),
                            func.jsonb_typeof(
                                sa.cast(
                                    Task.meta["audience_languages"],
                                    JSONB,
                                )
                            )
                            == "array",
                            sa.cast(
                                Task.meta["audience_languages"], JSONB
                            ).contains(
                                func.jsonb_build_array(
                                    UserNotificationPreference.language
                                ),
                            ),
                        ),
                    ),
                ),
            ),
        )
        .order_by(Task.id.asc())
        .limit(int(limit))
    )
    if after_id is not None:
        q = q.where(Task.id > int(after_id))

    return (await db.execute(q)).all()


async def has_task_bonus_history(
    db: AsyncSession, *, global_id: int, task_code: str
) -> bool:
    return bool(
        await db.scalar(
            sa.select(
                sa.exists().where(
                    TaskBonusLog.global_id == int(global_id),
                    TaskBonusLog.task_code == task_code,
                )
            )
        )
    )


async def read_partner_attempt_owner(
    db: AsyncSession,
    submission_id: int,
):
    query = (
        select(
            TaskSubmission.task_id,
            TaskSubmission.global_id,
            TaskSubmission.proof_text,
            TaskSubmission.proof_url,
            Task.code,
            Task.type,
            Task.meta,
            Task.bonus_efhc,
            Task.active,
            Task.limit_per_user,
        )
        .join(Task, Task.id == TaskSubmission.task_id)
        .where(
            TaskSubmission.id == int(submission_id),
        )
    )
    return (await db.execute(query)).one_or_none()


async def read_owner_submission_for_update(
    db: AsyncSession, *, task_id: int, global_id: int
):
    q = (
        select(TaskSubmission)
        .where(
            TaskSubmission.task_id == int(task_id),
            TaskSubmission.global_id == int(global_id),
        )
        .with_for_update()
    )
    return (await db.execute(q)).scalar_one_or_none()


def stage_admin_task(db: AsyncSession, obj: Task):
    db.add(obj)


async def refresh_admin_task(db: AsyncSession, obj: Task):
    await db.refresh(obj)


async def delete_admin_task_row(db: AsyncSession, obj: Task):
    await db.delete(obj)


async def read_user_template_metadata(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT meta FROM efhc_core.users "
            "WHERE global_id = :global_id LIMIT 1"
        ),
        params,
    )


async def read_system_template_content(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT content FROM efhc_core.system_templates "
            "WHERE key = :key"
        ),
        params,
    )


async def read_verified_telegram_subject(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT provider_subject "
            "FROM efhc_core.user_identities "
            "WHERE global_id = :global_id "
            "AND provider = 'telegram' "
            "AND provider_tenant = 'default' "
            "AND status = 'active' "
            "AND is_verified = TRUE LIMIT 1"
        ),
        params,
    )


async def read_task_for_moderation(db: AsyncSession, task_id: int):
    return await db.execute(
        select(Task).where(Task.id == int(task_id)).with_for_update()
    )


async def get_task_identity_map(db: AsyncSession, task_id: int):
    return await db.get(Task, int(task_id))
