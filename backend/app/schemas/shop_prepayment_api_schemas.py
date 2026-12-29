from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class StatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=128)


class RequestInput(StatusInput):
    sku: str
    method: str
    quantity: int = Field(strict=True)
    custom_efhc_amount_d8: Decimal | None = None


class PayInput(RequestInput):
    review_id: str = Field(pattern=r"^[0-9a-f]{64}$")
