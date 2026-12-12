from decimal import Decimal

import pytest

from app.core.system_locks import (
    BalanceSnapshot,
    LockViolation,
    assert_exchange_direction_kwh_to_efhc_only,
    assert_p2p_forbidden,
    ensure_user_non_negative_after,
)
from app.core.config_core import Settings
from app.core.system_locks import get_rate_base_d8, get_rate_vip_d8
from app.deps import d8
from app.services import sync_snapshot_service
from app.utils import quantize_efhc, quantize_kwh
from app.domain.finance.efhc_amounts import EFHC_DECIMALS
from app.domain.finance.external_amounts import atomic_decimals
from app.domain.panels_rules import PANEL_LIFETIME_DAYS, PANEL_PRICE_D8
from app.services import panels_service


def test_fixed_owner_economic_canon():
    assert PANEL_PRICE_D8 == panels_service.PANEL_PRICE == Decimal("100.00000000")
    assert PANEL_LIFETIME_DAYS == panels_service.PANEL_LIFETIME_DAYS == 180
    assert EFHC_DECIMALS == 8
    assert d8("1.234567899") == Decimal("1.23456789")
    assert atomic_decimals("TON") == 9
    assert atomic_decimals("USDT") == 6

    with pytest.raises(LockViolation):
        ensure_user_non_negative_after(
            BalanceSnapshot(main=Decimal("0"), bonus=Decimal("0")),
            Decimal("-0.00000001"),
            Decimal("0"),
        )
    with pytest.raises(LockViolation):
        assert_p2p_forbidden(1, 2)
    with pytest.raises(LockViolation):
        assert_exchange_direction_kwh_to_efhc_only(reverse=True)


def test_retired_env_keys_do_not_override_canon(monkeypatch):
    for key in ("GEN_PER_SEC_BASE_KWH", "GEN_PER_SEC_VIP_KWH",
                "EFHC_DECIMALS", "KWH_DECIMALS", "PANEL_LIFETIME_DAYS"):
        monkeypatch.setenv(key, "2")
    assert "GEN_PER_SEC_BASE_KWH" not in Settings.model_fields
    assert "GEN_PER_SEC_VIP_KWH" not in Settings.model_fields
    assert get_rate_base_d8() == Decimal("0.00000692")
    assert get_rate_vip_d8() == Decimal("0.00000741")
    assert panels_service.PANEL_LIFETIME_DAYS == 180
    assert sync_snapshot_service.d8("1.234567899") == Decimal("1.23456789")
    assert quantize_efhc("1.234567899") == Decimal("1.23456789")
    assert quantize_kwh("1.234567899") == Decimal("1.23456789")
