from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Literal

from app.domain.finance.shop_prices import (
    normalize_shop_external_price_d2,
)
from app.identity.api_contract import ApiExternalGlobalId
from app.schemas.id_schemas import ApiLifetimeId
from pydantic import BaseModel, Field, field_validator


class AdminOrderOut(BaseModel):
    order_id: ApiLifetimeId
    global_id: str | None = None
    status: str
    type: str
    item_code: str | None = None
    item_title: str | None = None
    payment_method: str | None = None
    quantity_efhc: str | None = None
    expected_amount: str | None = None
    paid_amount: str | None = None
    paid_asset: str | None = None
    paid_precision: int | None = None
    tx_hash: str | None = None
    memo: str | None = None
    payment_error_log: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    paid_at: str | None = None
    fulfilled_at: str | None = None


class AdminShopItemOut(BaseModel):
    id: ApiLifetimeId
    code: str
    sku: str
    title: str
    description: str = ""
    item_type: str
    is_active: bool
    status: str = "draft"
    quantity_efhc: str = ""
    image_url: str = ""
    price_efhc: str = ""
    price_ton: str = ""
    price_usdt: str = ""
    reference_price_efhc: str = ""
    reference_price_ton: str = ""
    reference_price_usdt: str = ""
    discount_percent_ton: int | None = None
    discount_percent_usdt: int | None = None
    discount_percent_efhc: int | None = None
    price_diagnostics: dict[str, str] = Field(default_factory=dict)
    pay_currencies: list[str] = Field(default_factory=list)
    category: str = "other"
    badge: str = ""
    action_mode: str = "checkout"
    external_url: str = ""
    delivery_mode: str = "manual"
    sort_order: int = 0
    history_count: int = 0
    history_tail: list[dict[str, Any]] = Field(default_factory=list)


class AdminShopItemUpsertIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    item_type: str = Field(
        default="EFHC_PACKAGE",
        min_length=1,
        max_length=64,
    )
    quantity_efhc: Decimal | None = None
    image_url: str | None = Field(default=None, max_length=2048)
    status: str = Field(default="draft", min_length=1, max_length=16)
    price_efhc: Decimal | None = None
    price_ton: Decimal | None = None
    price_usdt: Decimal | None = None
    pay_currencies: list[str] | None = None
    category: str | None = Field(default=None, max_length=64)
    badge: str | None = Field(default=None, max_length=64)
    action_mode: str = Field(default="checkout", max_length=32)
    external_url: str | None = Field(default=None, max_length=2048)
    delivery_mode: str | None = Field(default=None, max_length=32)
    sort_order: int = Field(default=0, ge=-100000, le=100000)

    @field_validator("price_ton", "price_usdt")
    @classmethod
    def _shop_external_price_d2(
        cls, value: Decimal | None
    ) -> Decimal | None:
        if value is None:
            return None
        normalized: Decimal = normalize_shop_external_price_d2(value)
        return normalized


class SetPriceIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)
    price_efhc: Decimal | None = None
    price_ton: Decimal | None = None
    price_usdt: Decimal | None = None
    reference_price_efhc: Decimal | None = None
    reference_price_ton: Decimal | None = None
    reference_price_usdt: Decimal | None = None
    pay_currencies: list[str] | None = None
    is_active: bool | None = None
    discount_currency: Literal["GRAM", "USDT", "EFHC"] | None = None
    discount_percent: int | None = Field(
        default=None, ge=0, le=20, strict=True
    )

    @field_validator(
        "price_ton",
        "price_usdt",
        "reference_price_ton",
        "reference_price_usdt",
    )
    @classmethod
    def _shop_external_price_d2(
        cls, value: Decimal | None
    ) -> Decimal | None:
        if value is None:
            return None
        normalized: Decimal = normalize_shop_external_price_d2(value)
        return normalized

    @field_validator("price_efhc", "reference_price_efhc")
    @classmethod
    def _shop_internal_price_d8(
        cls, value: Decimal | None
    ) -> Decimal | None:
        if value is None:
            return None
        if not value.is_finite() or value < 0:
            raise ValueError("SHOP_PRICE_INVALID")
        try:
            normalized = value.quantize(Decimal("0.00000001"))
        except ArithmeticError as exc:
            raise ValueError("SHOP_PRICE_INVALID") from exc
        if normalized != value:
            raise ValueError("SHOP_PRICE_D8_REQUIRED")
        return normalized


class SetItemStatusIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)
    status: str = Field(..., min_length=1, max_length=16)


class DeleteItemIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)


class NftRequestDecisionIn(BaseModel):
    decision: Literal["issued", "rejected"]
    reason: str = Field(..., min_length=1, max_length=512)
    delivery_tx_hash: str | None = Field(default=None, max_length=128)


class AdminOwnedVipNumbersOut(BaseModel):
    global_id: ApiExternalGlobalId
    numbers: list[Annotated[str, Field(pattern=r"^[0-9]{4}$")]]
