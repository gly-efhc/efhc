(
    'Ограниченный historical read-through idempotency после global_id '
    'cutover.\n\nНовые операции используют только ключи на основе '
    'canonical ``global_id``.\nLegacy key разрешён лишь для защиты '
    'replay уже записанных переводов.\n'
)

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class HistoricalIdempotencyKey:
    """Выбранный canonical либо historical ключ replay."""

    selected: str
    canonical: str
    legacy: str | None
    matched_existing: bool


async def choose_idempotency_key_with_history(
    db: AsyncSession,
    *,
    canonical_key: str,
    legacy_key: str | None = None,
) -> HistoricalIdempotencyKey:
    """Найти исторический ключ или выбрать ключ текущего режима.

    Сначала выполняется read-through обоих допустимых ключей. Если
    операция уже существует, повтор использует именно найденный ключ.
    Любая новая операция всегда получает canonical key на основе
    ``global_id``. Legacy key разрешён только для historical
    read-through.
    """

    canonical = str(canonical_key).strip()
    legacy = str(legacy_key).strip() if legacy_key else None
    if not canonical:
        raise ValueError("canonical idempotency key пуст")
    if legacy == canonical:
        legacy = None

    from app.crud.identity_owner_crud import (
        read_historical_idempotency_row,
    )

    row = await read_historical_idempotency_row(
        db, canonical=canonical, legacy=legacy
    )
    if row is not None:
        selected = str(row.idempotency_key)
        return HistoricalIdempotencyKey(
            selected=selected,
            canonical=canonical,
            legacy=legacy,
            matched_existing=True,
        )

    return HistoricalIdempotencyKey(
        selected=canonical,
        canonical=canonical,
        legacy=legacy,
        matched_existing=False,
    )


__all__ = [
    "HistoricalIdempotencyKey",
    "choose_idempotency_key_with_history",
]
