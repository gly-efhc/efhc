# backend/app/crud/panels_crud.py
# ======================================================================
# CRUD уровня БД для сущностей панелей:
# - создание панели пользователю (ставка per-sec);
# - выборка активных панелей с курсором (без OFFSET);
# - безопасная блокировка панелей под начисление (SKIP LOCKED);
# - накопление generated_kwh с округлением вниз до d8;
# - reconcile проверки целостности generated_kwh/last_generated_at.
#
# Канон:
# per-sec ставки берутся только из канонического кода через SSOT helper.
# В БД панель хранит base_gen_per_sec (Decimal d8).
# Денежных операций EFHC здесь нет: только данные панелей.
# ======================================================================
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

from app.core.config_core import get_settings
from app.core.logging_core import get_logger
from app.core.system_locks import (
    GEN_PER_SEC_BASE_KWH_CANON,
    get_rate_base_d8,
    get_rate_vip_d8,
)
from app.deps import d8
from app.domain.panels_rules import PANEL_LIFETIME_DAYS
from app.models.panels_models import Panel, panel_is_operational_clause
from app.models.user_models import User
from app.utils.cursor_codec import decode_cursor, encode_cursor
from sqlalchemy import (
    and_,
    desc,
    func,
    or_,
    select,
    text,
    tuple_,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
settings = get_settings()


# Канон per-sec ставок (SSOT helper; без локальных копий литералов)
def _canon_rate_base_d8() -> Decimal:
    return cast(Decimal, get_rate_base_d8())


def _canon_rate_vip_d8() -> Decimal:
    return cast(Decimal, get_rate_vip_d8())


# Максимум активных панелей у пользователя (канон)
MAX_PANELS: int = int(getattr(settings, "MAX_PANELS", 1000) or 1000)


# ======================================================================
# ВСПОМОГАТЕЛЬНОЕ: генерация курсора из записи панели
# ----------------------------------------------------------------------


def _make_cursor_for_panel(p: Panel) -> str:
    """
    Курсор строим по (created_at, id) — стабильный порядок, без OFFSET.
    """
    return cast(
        str,
        encode_cursor(
            {"ts": p.created_at.isoformat(), "id": int(p.id)}
        ),
    )


# ======================================================================
# CREATE
# ----------------------------------------------------------------------
async def create_panel(
    db: AsyncSession,
    *,
    global_id: int,
    base_gen_per_sec: Decimal | None = None,
    lifetime_days: int = PANEL_LIFETIME_DAYS,
    now: datetime | None = None,
) -> Panel:
    (
        'Reject direct creation: it bypasses paid atomic PNL '
        'issuance.\n\n    All purchases, including ADMIN actions and '
        'batch purchases, must go\n    through '
        'services.panels_service.activate_panel with Idempotency-Key.\n'
        '    Keeping this compatibility symbol fail-closed prevents '
        'legacy callers\n    from creating unnumbered, unpaid records '
        'on an existing TEST schema.\n    '
    )
    raise RuntimeError(
        "Direct panel creation is forbidden; use canonical paid "
        "panels_service.activate_panel with Idempotency-Key."
    )


# ======================================================================
# READ: одна панель, счётчики, лимиты
# ----------------------------------------------------------------------
async def get_panel(db: AsyncSession, panel_id: int) -> Panel | None:
    """Возвращает панель по id (или None)."""
    res = await db.execute(select(Panel).where(Panel.id == panel_id))
    return res.scalars().first()


async def count_active_by_user(db: AsyncSession, global_id: int) -> int:
    """Считает активные панели пользователя."""
    stmt = select(func.count(Panel.id)).where(
        and_(
            Panel.global_id == global_id,
            Panel.is_active.is_(True),
            panel_is_operational_clause(),
        )
    )
    res = await db.execute(stmt)
    return int(res.scalar_one() or 0)


# ======================================================================
# LIST: активные панели пользователя (курсоры без OFFSET)
# ----------------------------------------------------------------------
async def list_active_by_user_cursor(
    db: AsyncSession,
    *,
    global_id: int,
    limit: int = 50,
    next_cursor: str | None = None,
    asc: bool = False,
) -> tuple[list[Panel], str | None]:
    """
    Возвращает страницу активных панелей пользователя.
    Пагинация — по курсору (created_at, id), без OFFSET.
    """
    limit = max(1, min(int(limit), 200))

    created_from: datetime | None = None
    id_from: int | None = None
    if next_cursor:
        payload = decode_cursor(next_cursor)
        ts = payload.get("ts")
        created_from = datetime.fromisoformat(ts) if ts else None
        raw_id = payload.get("id")
        if raw_id is not None:
            id_from = int(raw_id or 0)

    q = select(Panel).where(
        and_(
            Panel.global_id == global_id,
            Panel.is_active.is_(True),
            panel_is_operational_clause(),
        )
    )

    if created_from is not None and id_from is not None:
        # курсор: (created_at, id)
        if asc:
            q = q.where(
                or_(
                    Panel.created_at > created_from,
                    and_(
                        Panel.created_at == created_from,
                        Panel.id > id_from,
                    ),
                )
            )
        else:
            q = q.where(
                or_(
                    Panel.created_at < created_from,
                    and_(
                        Panel.created_at == created_from,
                        Panel.id < id_from,
                    ),
                )
            )

    # порядок стабилен, курсор построен аналогично
    if asc:
        q = q.order_by(Panel.created_at.asc(), Panel.id.asc())
    else:
        q = q.order_by(Panel.created_at.desc(), Panel.id.desc())

    q = q.limit(limit)
    res = await db.execute(q)
    items: list[Panel] = list(res.scalars().all())

    next_c = None
    if items and len(items) == limit:
        next_c = _make_cursor_for_panel(items[-1])
    return items, next_c


# ======================================================================
# LOCK-FETCH: выдача активных панелей для начисления энергии
# ----------------------------------------------------------------------
async def lock_active_panels_for_energy(
    db: AsyncSession,
    *,
    limit: int = 500,
) -> list[Panel]:
    """
    Возвращает пакет активных панелей под начисление,
    с FOR UPDATE SKIP LOCKED.
    блокируя их SKIP LOCKED — чтобы несколько воркеров не обрабатывали
    одни и те же панели.
    Порядок: по id (стабильно).
    """
    limit = max(1, min(int(limit), 2000))
    q = (
        select(Panel)
        .where(
            Panel.is_active.is_(True),
            panel_is_operational_clause(),
        )
        .order_by(Panel.id.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    res = await db.execute(q)
    panels: list[Panel] = list(res.scalars().all())
    return panels


# ======================================================================
# UPDATE: накапливание энергии по панели
# ----------------------------------------------------------------------
async def accrue_generated_kwh(
    db: AsyncSession,
    *,
    panel_id: int,
    delta_kwh: Decimal,
    new_last_generated_at: datetime | None = None,
) -> Panel | None:
    """Накопить generated_kwh на панели и обновить last_generated_at."""

    if delta_kwh <= 0:
        # ничего не делаем — это не ошибка
        logger.debug(
            "accrue_generated_kwh: skip non - positive "
            "delta (panel_id=%s, delta=%s)",
            panel_id,
            delta_kwh,
        )
        res = await db.execute(
            select(Panel).where(Panel.id == panel_id)
        )
        return res.scalars().first()

    stmt = select(Panel).where(
        and_(
            Panel.id == panel_id,
            Panel.is_active.is_(True),
            panel_is_operational_clause(),
        )
    )
    res = await db.execute(stmt)
    p: Panel | None = res.scalars().first()
    if not p:
        return None

    # вычисляем новое значение
    new_val = d8(Decimal(p.generated_kwh or 0) + Decimal(delta_kwh))
    p.generated_kwh = new_val
    if new_last_generated_at:
        p.last_generated_at = new_last_generated_at
    await db.flush()
    return p


# ======================================================================
# RECONCILE / HEALING: самовосстановительные помощники
# ----------------------------------------------------------------------
async def reconcile_negative_or_nulls(db: AsyncSession) -> int:
    """
    ИИ-защита: приводит поля generated_kwh к допустимым значениям.
    • Если где-то generated_kwh < 0 — поднимаем до 0.
    • last_generated_at NULL — ставим created_at.
    Возвращает количество «подлеченных» строк.
    """
    fixed = 0

    # generated_kwh < 0 → 0
    stmt = select(Panel).where(
        and_(Panel.generated_kwh.isnot(None), Panel.generated_kwh < 0)
    )
    res = await db.execute(stmt)
    bad_panels: list[Panel] = list(res.scalars().all())
    for p in bad_panels:
        p.generated_kwh = d8(0)
        fixed += 1

    # last_generated_at is NULL → created_at
    stmt = select(Panel).where(Panel.last_generated_at.is_(None))
    res = await db.execute(stmt)
    missing_ts: list[Panel] = list(res.scalars().all())
    for p in missing_ts:
        p.last_generated_at = p.created_at
        fixed += 1

    if fixed:
        await db.flush()
        logger.warning("reconcile_negative_or_nulls: fixed=%s", fixed)
    return fixed


# ======================================================================
# ВСПОМОГАТЕЛЬНОЕ: правка ставки на канон (если нужно).
# ----------------------------------------------------------------------
async def force_reset_base_rate_to_canon(
    db: AsyncSession,
    *,
    panel_ids: Sequence[int],
) -> int:
    """
    Опционально: для аварийного исправления панелей, которым ошибочно
    проставили «не каноническую» ставку base_gen_per_sec.
    Здесь просто возвращаем значение на GEN_PER_SEC_BASE_KWH (не VIP!).
    Возвращает число обновлённых строк.
    """
    if not panel_ids:
        return 0
    q = (
        update(Panel)
        .where(Panel.id.in_(list(panel_ids)))
        .values(base_gen_per_sec=d8(GEN_PER_SEC_BASE_KWH_CANON))
    )
    res = await db.execute(q.returning(Panel.id))
    n = len(list(res.scalars().all()))
    if n:
        await db.flush()
        logger.warning("force_reset_base_rate_to_canon: fixed=%s", n)
    return n


# ======================================================================
# Пояснения для ревью:
# • archive — это состояние строки Panel: is_active=false + archived_at;
#   отдельной таблицы архива нет.
# • lock_active_panels_for_energy использует SKIP LOCKED между workers.
# • accrue_generated_kwh изменяет только энергию панели, не EFHC
# balances.
# ======================================================================


async def lock_user_row(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            SELECT global_id, is_vip,
                   main_balance, bonus_balance,
                   total_generated_kwh, available_kwh
              FROM efhc_core.users
             WHERE global_id = :global_id
             FOR UPDATE
            """
        ),
        params,
    )


async def count_operational_panels(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n            SELECT COUNT(*)\n            FROM '
                'efhc_core.panels\n            WHERE global_id = '
                ':global_id\n              AND expires_at > :now_utc\n '
                '             AND COALESCE((meta ->> '
                "'protectively_voided')::boolean, FALSE) = FALSE\n     "
                '       '
            
        ),
        params,
    )


async def ensure_public_id_counter(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            INSERT INTO efhc_core.app_settings (key, value)
            VALUES (:key, '0')
            ON CONFLICT (key) DO NOTHING
            """
        ),
        params,
    )


async def lock_public_id_counter(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT value FROM efhc_core.app_settings
            WHERE key = :key FOR UPDATE
            """
        ),
        params,
    )


async def read_max_public_id(db: AsyncSession):
    return await db.execute(
        text(
            """
                SELECT public_id FROM efhc_core.panels
                WHERE public_id >= 'PNL-00000001'
                  AND public_id <= 'PNL-99999999'
                ORDER BY public_id DESC LIMIT 1
                """
        )
    )


async def has_any_panel(db: AsyncSession):
    return await db.execute(
        text("SELECT EXISTS (SELECT 1 FROM efhc_core.panels)")
    )


async def advance_public_id_counter(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.app_settings
               SET value = :next_value, updated_at = NOW()
             WHERE key = :key
            """
        ),
        params,
    )


async def read_panel_public_ids(
    db: AsyncSession, *, panel_ids: list[int]
):
    return await db.execute(
        select(Panel.id, Panel.public_id, Panel.global_id).where(
            Panel.id.in_(panel_ids)
        )
    )


async def insert_panel_batch(
    db: AsyncSession, params: dict[str, Any], *, values: str
):
    return await db.execute(
        text(
            f"""
        INSERT INTO efhc_core.panels
          (
            global_id, public_id, activated_at, created_at,
            expires_at, last_generated_at, base_gen_per_sec,
            generated_kwh, is_active, is_archived, archived_at
          )
        SELECT
          :global_id, source.public_id, :activated_at, :created,
          :expires, :last_gen, :base_rate, 0, TRUE, FALSE, NULL
        FROM (VALUES {values}) AS source(public_id)
        RETURNING id, public_id
        """
        ),
        params,
    )


async def read_activation_meta(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT meta
                FROM efhc_core.efhc_transfers_log
                WHERE idempotency_key = :idk
                LIMIT 1
                """
        ),
        params,
    )


async def lock_split_panels(db: AsyncSession, *, panel_ids: list[int]):
    return await db.execute(
        select(Panel).where(Panel.id.in_(panel_ids)).with_for_update()
    )


async def archive_owner_panel(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                '\n            UPDATE efhc_core.panels\n            '
                'SET is_archived = TRUE,\n                is_active = '
                'FALSE,\n                archived_at = :now\n          '
                '  WHERE id = :panel_id\n              AND global_id = '
                ':global_id\n              AND COALESCE((meta ->> '
                "'protectively_voided')::boolean, FALSE) = FALSE\n     "
                '       '
            
        ),
        params,
    )


async def read_panel_page(
    db: AsyncSession,
    *,
    global_id: int,
    kind: str,
    server_now_utc: datetime,
    c_at: datetime | None,
    last_id: int,
    limit: int,
):
    act_at = func.coalesce(Panel.activated_at, Panel.created_at)
    stmt = select(
        Panel.id,
        Panel.public_id,
        act_at.label("act_at"),
        Panel.expires_at,
        Panel.base_gen_per_sec,
        Panel.generated_kwh,
        Panel.archived_at,
        select(User.meta["temporal_energy_enabled"].as_boolean())
        .where(User.global_id == int(global_id))
        .scalar_subquery()
        .label("temporal_enabled"),
    ).where(
        Panel.global_id == int(global_id),
        panel_is_operational_clause(),
    )

    if kind == "active":
        stmt = stmt.where(Panel.expires_at > server_now_utc)
    else:
        stmt = stmt.where(Panel.expires_at <= server_now_utc)

    if c_at is not None and last_id > 0:
        stmt = stmt.where(
            tuple_(act_at, Panel.id) < (c_at, int(last_id))
        )

    stmt = stmt.order_by(desc(act_at), desc(Panel.id)).limit(
        int(limit) + 1
    )
    return (await db.execute(stmt)).fetchall()


async def read_panel_summary(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                '\n                SELECT\n                  COUNT(*) '
                'FILTER (WHERE expires_at > :now_utc),\n               '
                '   COALESCE(SUM(generated_kwh), 0),\n                 '
                ' MIN(expires_at) FILTER (\n                      '
                'WHERE expires_at > :now_utc\n                  ),\n   '
                "               (SELECT COALESCE(u.meta->>'temporal_ene"
                "rgy_enabled','false')='true'\n                     "
                'FROM efhc_core.users u WHERE u.global_id=:global_id)\n'
                '                FROM efhc_core.panels\n               '
                ' WHERE global_id = :global_id\n                  AND '
                "COALESCE((meta ->> 'protectively_voided')::boolean, "
                'FALSE) = FALSE\n                '
            
        ),
        params,
    )


async def archive_expired_panels(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n            WITH cte AS (\n                SELECT '
                'id\n                FROM efhc_core.panels\n           '
                '     WHERE is_active = TRUE\n                  AND '
                'expires_at <= :now\n                  AND '
                "COALESCE((meta ->> 'protectively_voided')::boolean, "
                'FALSE) = FALSE\n                ORDER BY id\n         '
                '       LIMIT :lim\n                FOR UPDATE SKIP '
                'LOCKED\n            )\n            UPDATE '
                'efhc_core.panels AS p\n               SET is_active = '
                'FALSE,\n                   is_archived = TRUE,\n      '
                '             archived_at = :now\n            FROM '
                'cte\n            WHERE p.id = cte.id\n            '
                'RETURNING p.id\n            '
            
        ),
        params,
    )
