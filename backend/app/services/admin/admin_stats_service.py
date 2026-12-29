# backend/app/services/admin/admin_stats_service.py
# ===================================================================
# EFHC Bot — Статистика для админ-панели
# (монеты, панели, рефералы, магазин)
# ------------------------------------------------------------------
# Назначение:
# • Даёт агрегированную статистику для дашборда админки:
# - монеты EFHC (основной/бонусный баланс пользователей + Банк),
# - энергия kWh (доступная и общая генерация),
# - панели (активные/истёкшие + топ-пользователи),
# - рефералки (кол-во, прямые бонусы, пороги),
# - магазин (заказы, эквивалент EFHC, разбивка по товарам).
#
# Ключевые инварианты (канон):
# • Никаких P2P-переводов — вся статистика по денежным потокам строится
# ИСКЛЮЧИТЕЛЬНО по движениям Банк ↔ Пользователь
# (через efhc_transfers_log)
# и по агрегированным балансам.
# • Все EFHC храним раздельно:
# users.main_balance       — основной баланс;
# users.bonus_balance      — бонусный баланс;
# efhc_core.bank_balance.balance — баланс Банка EFHC.
# • Энергия:
# users.available_kwh       — доступно к обмену;
# users.total_generated_kwh — общая генерация
# (для рейтингов/достижений).
# • Статистика только читает данные и НЕ меняет состояние.
#
# ИИ-защита:
# • Все запросы обёрнуты в try/except — при частичной ошибке модуль
# логирует проблему и возвращает «нулевые» безопасные значения, а не
# падает, чтобы не ломать админку.
# • В health_snapshot() дополнительно выявляем базовые аномалии:
# - отрицательные балансы EFHC;
# - отрицательные kWh;
# - расхождение между «учтёнными EFHC» и условным total_efhc.
# ===================================================================

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from app.core.config_core import get_settings
from app.core.logging_core import get_logger
from app.core.sql_aliases_core import canon_schema
from app.core.utils_core import (
    format_decimal_str,
    quantize_decimal,
)
from app.crud.admin import admin_stats_crud as crud
from pydantic import BaseModel, Field
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
S = get_settings()

SCHEMA_CORE: str = canon_schema(
    getattr(S, "DB_SCHEMA_CORE", "efhc_core") or "efhc_core",
)
SCHEMA_ADMIN: str = canon_schema(
    getattr(S, "DB_SCHEMA_ADMIN", "efhc_admin") or "efhc_admin",
)


# ===================================================================
# DTO-модели для статистики
# ===================================================================


class CoinsStats(BaseModel):
    """Сводка по EFHC и kWh в системе."""

    total_user__main__efhc: str = Field(
        ...,
        description=(
            "Суммарный основной баланс EFHC у всех пользователей"
        ),
    )
    total_user_bonus_efhc: str = Field(
        ...,
        description=(
            "Суммарный бонусный баланс EFHC у всех пользователей"
        ),
    )
    total_bank_efhc: str = Field(
        ...,
        description="Баланс EFHC Банка (центральный кошелёк)",
    )
    total_available_kwh: str = Field(
        ...,
        description="Сумма доступной энергии kWh (available_kwh)",
    )
    total_generated_kwh: str = Field(
        ...,
        description=("Суммарная генерация kWh (total_generated_kwh)"),
    )
    total_efhc_in_system: str = Field(
        ...,
        description=("Итого EFHC в системе (пользователи+банк)"),
    )


class PanelsStats(BaseModel):
    """Статистика по панелям."""

    total_active_panels: int = Field(
        ...,
        description="Количество активных панелей",
    )
    total_inactive_panels: int = Field(
        ...,
        description="Количество неактивных/истёкших панелей",
    )
    top_users_by_panels: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "Топ пользователей по количеству активных панелей"
        ),
    )


class ReferralsStats(BaseModel):
    """Статистика по рефералкам."""

    total_referrals: int = Field(
        ...,
        description=("Количество реферальных связей (referral_links)"),
    )
    total_direct_bonus_paid_efhc: str = Field(
        ...,
        description=(
            "Сумма прямых реферальных бонусов (EFHCb, бонусный баланс)"
        ),
    )
    total_threshold_bonus_paid_efhc: str = Field(
        ...,
        description=(
            "Сумма пороговых реферальных бонусов "
            "(EFHCb, бонусный баланс)"
        ),
    )
    # direct + threshold = всё выплачено с банка за рефералов
    thresholds_paid_counts: dict[str, int] = Field(
        default_factory=dict,
        description=(
            "Сколько раз выплачен каждый порог (threshold → count)"
        ),
    )


class ShopStats(BaseModel):
    """Статистика магазина (по EFHC-эквиваленту)."""

    total_orders: int = Field(
        ...,
        description="Количество оплаченных/доставленных заказов",
    )
    total_amount_efhc_equiv: str = Field(
        ...,
        description=("Суммарный объём заказов в EFHC-эквиваленте"),
    )
    items_breakdown: dict[str, int] = Field(
        default_factory=dict,
        description=(
            "Разбивка по кодам товаров: item_code → количество"
        ),
    )


class SystemStats(BaseModel):
    """Комплексная сводка для дашборда."""

    coins: CoinsStats
    panels: PanelsStats
    referrals: ReferralsStats
    shop: ShopStats


class StatsHealthSnapshot(BaseModel):
    """
    Лёгкая самодиагностика статистики:
      • признаки неконсистентности/аномалий;
      • агрегированные показатели, полезные для мониторинга.
    """

    negative_user__main__balances: int
    negative_user_bonus_balances: int
    negative_user_available_kwh: int
    total_efhc_reported: str
    total_efhc_recomputed: str
    mismatch_efhc_flag: bool


def _required_active_from_metadata(raw: str | None) -> int | None:
    (
        'Read the recorded payout threshold; never infer missing '
        'metadata.'
    )
    if raw is None:
        return None
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("required_active")
    return value if type(value) is int and value > 0 else None


# ===================================================================
# AdminStatsService — сервис статистики
# ===================================================================


class AdminStatsService:
    """
    Высокоуровневый сервис статистики (READ - ONLY).
    Используется фасадом AdminService и админ - роутами.
    """

    # --------------------------------------------------------------
    # Монеты EFHC и энергия kWh
    # --------------------------------------------------------------

    @staticmethod
    async def get_coins_stats(db: AsyncSession) -> CoinsStats:
        """Сводка EFHC (основной+бонусный+банк) и kWh (доступ/всего)."""
        total_main = Decimal("0")
        total_bonus = Decimal("0")
        total_avail_kwh = Decimal("0")
        total_gen_kwh = Decimal("0")
        total_bank = Decimal("0")

        # 1) Суммы по пользователям и банку
        try:
            r_users = await crud.user_totals(db)
            users_row = r_users.fetchone()
            if users_row:
                total_main = quantize_decimal(
                    Decimal(str(users_row.total_main or "0")), 8, "DOWN"
                )
                total_bonus = quantize_decimal(
                    Decimal(str(users_row.total_bonus or "0")),
                    8,
                    "DOWN",
                )
                total_avail_kwh = quantize_decimal(
                    Decimal(str(users_row.total_avail_kwh or "0")),
                    8,
                    "DOWN",
                )
                total_gen_kwh = quantize_decimal(
                    Decimal(str(users_row.total_gen_kwh or "0")),
                    8,
                    "DOWN",
                )
            r_bank = await crud.bank_balance(db)
            bank_balance = r_bank.scalar_one_or_none()
            if bank_balance is not None:
                total_bank = quantize_decimal(
                    Decimal(str(bank_balance)),
                    8,
                    "DOWN",
                )
        except Exception as e:
            logger.error(
                "AdminStatsService.get_coins_stats: "
                "ошибка при чтении efhc_core.bank_balance: %s",
                e,
            )

        total_efhc = quantize_decimal(
            total_main + total_bonus + total_bank,
            8,
            "DOWN",
        )

        return CoinsStats(
            total_user__main__efhc=format_decimal_str(total_main, 8),
            total_user_bonus_efhc=format_decimal_str(total_bonus, 8),
            total_bank_efhc=format_decimal_str(total_bank, 8),
            total_available_kwh=format_decimal_str(total_avail_kwh, 8),
            total_generated_kwh=format_decimal_str(total_gen_kwh, 8),
            total_efhc_in_system=format_decimal_str(total_efhc, 8),
        )

    # --------------------------------------------------------------
    # Панели: активные/истёкшие и топ-пользователи
    # --------------------------------------------------------------

    @staticmethod
    async def get_panels_stats(db: AsyncSession) -> PanelsStats:
        """Статистика панелей: активные/истёкшие, топ-20 по активным."""
        total_active = 0
        total_inactive = 0
        top: list[dict[str, Any]] = []

        # 1) Активные/неактивные панели
        try:
            r1 = await crud.panel_counts(db)
            x = r1.fetchone()
            if x:
                total_active = int(x.active_cnt or 0)
                total_inactive = int(x.inactive_cnt or 0)
        except Exception as e:
            logger.error(
                "AdminStatsService.get_panels_stats: "
                "ошибка агрегации по панелям: %s",
                e,
            )

        # 2) Топ пользователей по активным панелям
        try:
            r2: Result = await crud.panel_top(db)
            for row in r2.fetchall():
                top.append(
                    {
                        "global_id": f"{int(row.global_id):010d}",
                        "active_panels": int(row.c),
                    }
                )
        except Exception as e:
            logger.error(
                "AdminStatsService.get_panels_stats: "
                "ошибка выборки top_users_by_panels: %s",
                e,
            )

        return PanelsStats(
            total_active_panels=total_active,
            total_inactive_panels=total_inactive,
            top_users_by_panels=top,
        )

    # --------------------------------------------------------------
    # Реферальная статистика: количества, прямые и пороговые бонусы
    # --------------------------------------------------------------

    @staticmethod
    async def get_referrals_stats(db: AsyncSession) -> ReferralsStats:
        """
        Статистика рефералок:
          • всего реферальных связей (referral_links);
          • сумма прямых бонусов (reason = 'referral_active_unit');
          • сумма пороговых бонусов (reason = 'referral_level_bonus');
          • сколько раз выплачен каждый порог (threshold → count).
        """
        total_refs = 0
        total_direct = Decimal("0")
        total_threshold = Decimal("0")
        thresholds_paid: dict[str, int] = {}

        # 1) Общее число рефералов
        try:
            r1: Result = await crud.referral_count(db)
            row = r1.fetchone()
            if row:
                total_refs = int(row.cnt or 0)
        except Exception as e:
            logger.error(
                "AdminStatsService.get_referrals_stats: "
                "ошибка COUNT(referral_links): %s",
                e,
            )

        # 2) Прямые бонусы (reason='referral_active_unit')
        try:
            r2: Result = await crud.direct_bonus(db)
            row2 = r2.fetchone()
            if row2:
                total_direct = quantize_decimal(
                    Decimal(str(row2.total_direct or "0")),
                    8,
                    "DOWN",
                )
        except Exception as e:
            logger.error(
                "AdminStatsService.get_referrals_stats: "
                "ошибка SUM(referral_active_unit): %s",
                e,
            )

        # 3) Пороговые бонусы (reason='referral_level_bonus')
        try:
            r3: Result = await crud.threshold_bonus(db)
            row3 = r3.fetchone()
            if row3:
                total_threshold = quantize_decimal(
                    Decimal(str(row3.total_threshold or "0")),
                    8,
                    "DOWN",
                )
        except Exception as e:
            logger.error(
                "AdminStatsService.get_referrals_stats: "
                "ошибка SUM(referral_level_bonus): %s",
                e,
            )

        # 4) Сколько раз выплачен каждый порог
        try:
            payments = await crud.stream_threshold_payment_metadata(db)
            unclassified = 0
            counts: dict[str, int] = {}
            try:
                async for raw in payments:
                    threshold = _required_active_from_metadata(raw)
                    if threshold is None:
                        unclassified += 1
                        continue
                    key = str(threshold)
                    counts[key] = counts.get(key, 0) + 1
            finally:
                await payments.close()
            thresholds_paid = dict(
                sorted(counts.items(), key=lambda item: int(item[0]))
            )
            if unclassified:
                logger.warning(
                    (
                        'AdminStatsService.get_referrals_stats: %s '
                        'level payments lack valid required_active '
                        'metadata'
                    ),
                    unclassified,
                )
        except Exception as e:
            logger.error(
                "AdminStatsService.get_referrals_stats: "
                "ошибка агрегации пороговых выплат: %s",
                e,
            )

        return ReferralsStats(
            total_referrals=total_refs,
            total_direct_bonus_paid_efhc=format_decimal_str(
                total_direct, 8
            ),
            total_threshold_bonus_paid_efhc=format_decimal_str(
                total_threshold, 8
            ),
            thresholds_paid_counts=thresholds_paid,
        )

    # --------------------------------------------------------------
    # Commerce-domain Shop: заказы, EFHC-эквив, разбивка по товарам
    # --------------------------------------------------------------

    @staticmethod
    async def get_shop_stats(db: AsyncSession) -> ShopStats:
        """Статистика commerce-domain Shop, не Hub manager."""
        total_orders = 0
        total_efhc_equiv = Decimal("0")
        breakdown: dict[str, int] = {}

        # 1) Общая статистика
        try:
            r1: Result = await crud.shop_totals(db)
            row = r1.fetchone()
            if row:
                total_orders = int(row.cnt or 0)
                total_efhc_equiv = quantize_decimal(
                    Decimal(str(row.total_efhc or "0")),
                    8,
                    "DOWN",
                )
        except Exception as e:
            logger.error(
                "AdminStatsService.get_shop_stats: "
                "ошибка агрегации shop_orders: %s",
                e,
            )

        # 2) Разбивка по товарам
        try:
            r2: Result = await crud.shop_breakdown(db)
            for row in r2.fetchall():
                breakdown[str(row.item_code)] = int(row.cnt or 0)
        except Exception as e:
            logger.error(
                "AdminStatsService.get_shop_stats: "
                "ошибка разбивки по item_code: %s",
                e,
            )

        return ShopStats(
            total_orders=total_orders,
            total_amount_efhc_equiv=format_decimal_str(
                total_efhc_equiv, 8
            ),
            items_breakdown=breakdown,
        )

    # --------------------------------------------------------------
    # Комплексная сводка
    # --------------------------------------------------------------

    @staticmethod
    async def get_system_stats(db: AsyncSession) -> SystemStats:
        """Сводка дашборда: coins/panels/referrals/shop-commerce."""
        coins = await AdminStatsService.get_coins_stats(db)
        panels = await AdminStatsService.get_panels_stats(db)
        refs = await AdminStatsService.get_referrals_stats(db)
        shop = await AdminStatsService.get_shop_stats(db)
        return SystemStats(
            coins=coins,
            panels=panels,
            referrals=refs,
            shop=shop,
        )

    # --------------------------------------------------------------
    # Лёгкий health-чек статистики (ИИ-самодиагностика)
    # --------------------------------------------------------------

    @staticmethod
    async def health_snapshot(db: AsyncSession) -> StatsHealthSnapshot:
        """
        Проводит лёгкую самодиагностику статистики:
          • количество пользователей с отрицательными EFHC/kWh;
          • сравнение total_efhc_in_system из get_coins_stats с грубо
            пересчитанной суммой (для выявления расхождений).
        """
        negatives_main = 0
        negatives_bonus = 0
        negatives_kwh = 0

        # Проверяем отрицательные значения на users
        try:
            r1 = await crud.negative_counts(db)
            row = r1.fetchone()
            if row:
                negatives_main = int(row.neg_main or 0)
                negatives_bonus = int(row.neg_bonus or 0)
                negatives_kwh = int(row.neg_kwh or 0)
        except Exception as e:
            logger.error(
                "AdminStatsService.health_snapshot: "
                "ошибка проверки отрицательных значений: %s",
                e,
            )

        # Сравнение total_efhc_in_system по двум методам:
        coins = await AdminStatsService.get_coins_stats(db)

        # Пересчёт: users.main + users.bonus + efhc_core.bank_balance
        recomputed = Decimal("0")
        try:
            r2: Result = await crud.recomputed_user_totals(db)
            row2 = r2.fetchone()
            if row2:
                m = quantize_decimal(
                    Decimal(str(row2.total_main or "0")),
                    8,
                    "DOWN",
                )
                b = quantize_decimal(
                    Decimal(str(row2.total_bonus or "0")),
                    8,
                    "DOWN",
                )
            else:
                m = Decimal("0")
                b = Decimal("0")

            r3 = await crud.bank_balance(db)
            bank_balance = r3.scalar_one_or_none()
            if bank_balance is not None:
                bank_val = quantize_decimal(
                    Decimal(str(bank_balance)),
                    8,
                    "DOWN",
                )
            else:
                bank_val = Decimal("0")

            recomputed = quantize_decimal(
                m + b + bank_val,
                8,
                "DOWN",
            )
        except Exception as e:
            logger.error(
                "AdminStatsService.health_snapshot: "
                "ошибка пересчёта EFHC: %s",
                e,
            )

        reported = Decimal(coins.total_efhc_in_system)
        mismatch_flag = reported != recomputed

        return StatsHealthSnapshot(
            negative_user__main__balances=negatives_main,
            negative_user_bonus_balances=negatives_bonus,
            negative_user_available_kwh=negatives_kwh,
            total_efhc_reported=format_decimal_str(reported, 8),
            total_efhc_recomputed=format_decimal_str(recomputed, 8),
            mismatch_efhc_flag=bool(mismatch_flag),
        )


__all__ = [
    "CoinsStats",
    "PanelsStats",
    "ReferralsStats",
    "ShopStats",
    "SystemStats",
    "StatsHealthSnapshot",
    "AdminStatsService",
]
