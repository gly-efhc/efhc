"""Чистые D8-правила Панелей, не зависящие от БД.

Канон владельца от 2026-10-21:
- цена активации одной Панели = 100 EFHC;
- оплата EFHCb -> EFHCm -> недостающие kWh;
"""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from app.standards.finance_rules import SpendBreakdown, d8

PANEL_PRICE_D8: Final[Decimal] = d8("100")
PANEL_LIFETIME_DAYS: Final[int] = 180


def allocate_panel_payment_splits(
    *,
    panel_ids: list[int],
    spent_bonus: Decimal,
    spent_main: Decimal,
) -> dict[int, SpendBreakdown]:
    (
        'Разложить batch-платёж на Panel ID в порядке создания.\n'
        '\n'
        '    Канон оплаты всего batch — EFHCb -> EFHCm. Поэтому та же '
        'последовательность\n'
        '    применяется к Панелям в ``panels_created_ids``: каждая '
        'цена 100 EFHC.\n'
        '    '
    )

    ids = [int(value) for value in panel_ids]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("PANEL_PAYMENT_IDS_INVALID")

    bonus_left = d8(spent_bonus)
    main_left = d8(spent_main)
    expected = d8(PANEL_PRICE_D8 * Decimal(len(ids)))
    if (
        bonus_left < 0
        or main_left < 0
        or d8(bonus_left + main_left) != expected
    ):
        raise ValueError("PANEL_PAYMENT_TOTAL_MISMATCH")

    result: dict[int, SpendBreakdown] = {}
    for panel_id in ids:
        bonus_part = d8(min(bonus_left, PANEL_PRICE_D8))
        main_part = d8(PANEL_PRICE_D8 - bonus_part)
        if main_part > main_left:
            raise ValueError("PANEL_PAYMENT_ALLOCATION_MISMATCH")
        result[panel_id] = SpendBreakdown(
            bonus_part=bonus_part,
            main_part=main_part,
        )
        bonus_left = d8(bonus_left - bonus_part)
        main_left = d8(main_left - main_part)

    if bonus_left != d8("0") or main_left != d8("0"):
        raise ValueError("PANEL_PAYMENT_ALLOCATION_REMAINDER")
    return result


__all__ = [
    "PANEL_PRICE_D8",
    "PANEL_LIFETIME_DAYS",
    "allocate_panel_payment_splits",
]
