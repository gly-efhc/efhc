from __future__ import annotations

from decimal import Decimal

from app.schemas.id_schemas import ApiLifetimeId
from pydantic import BaseModel, Field, field_validator


class ExchangePreviewOut(BaseModel):
    ok: bool
    available_kwh: str
    max_exchangeable_kwh: str
    rate_kwh_to_efhc: str
    detail: str


class ExchangeConvertIn(BaseModel):
    amount_kwh: str | None = Field(
        None,
        description=(
            "Сколько kWh обменять (строка до 8 знаков). "
            "Если пропустить — обменять максимум."
        ),
    )
    client_nonce: str | None = Field(
        None,
        description=(
            "Альтернатива заголовку Idempotency-Key "
            "(строка идемпотентности)."
        ),
    )

    @field_validator("amount_kwh")
    @classmethod
    def _valid_amount(cls, v: str | None) -> str | None:
        if v is None or not str(v).strip():
            return None
        try:
            Decimal(str(v))
        except Exception as err:
            raise ValueError("amount_kwh должно быть числом") from err
        return str(v)


class ExchangeConvertOut(BaseModel):
    ok: bool
    exchanged_kwh: str
    credited_efhc: str
    new_available_kwh: str
    new__main__balance: str
    log_id: ApiLifetimeId | None = None
    detail: str


class ExchangeHistoryItem(BaseModel):
    id: ApiLifetimeId
    created_at: str
    amount_kwh: str
    amount_efhc: str
    reason: str


class ExchangeHistoryOut(BaseModel):
    items: list[ExchangeHistoryItem]
    next_cursor: str | None = None
