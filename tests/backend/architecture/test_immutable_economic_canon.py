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
from app.core.utils_core import quantize_decimal
from app.domain.finance import ton_assets
from app.services.jetton_parsing_service import is_strict_usdt_master, parse_payment_intent_transport_from_tx
from types import SimpleNamespace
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
    assert quantize_decimal("1.234567899", EFHC_DECIMALS) == Decimal("1.23456789")


def test_canonical_ton_asset_identity_rejects_env_substitution(monkeypatch):
    fake_master = "0:" + "33" * 32
    monkeypatch.setenv("EFHC_JETTON_MASTER_ADDRESS", fake_master)
    monkeypatch.setenv("USDT_JETTON_MASTER_ADDRESS", fake_master)
    monkeypatch.setenv("EFHC_JETTON_DECIMALS", "2")
    for key in ("TON_NFT_COLLECTION", "VIP_NFT_COLLECTION", "GETGEMS_COLLECTION"):
        monkeypatch.setenv(key, fake_master)
    settings = Settings(ENV="ci", _env_file=None)
    assert settings.EFHC_JETTON_MASTER_ADDRESS == ton_assets.EFHC_JETTON_MASTER_ADDRESS
    assert settings.USDT_JETTON_MASTER_ADDRESS == ton_assets.USDT_JETTON_MASTER_ADDRESS
    assert settings.EFHC_JETTON_DECIMALS == 8
    assert "TON_NFT_COLLECTION" not in Settings.model_fields
    assert settings.TON_NFT_COLLECTION == ton_assets.EFHC_VIP_NFT_COLLECTION_ADDRESS
    from app.services import nft_check_service
    assert nft_check_service.TON_NFT_COLLECTION == ton_assets.EFHC_VIP_NFT_COLLECTION_ADDRESS
    assert not is_strict_usdt_master(jetton_master=fake_master)
    assert is_strict_usdt_master(jetton_master=ton_assets.USDT_JETTON_MASTER_ADDRESS)
    fake = SimpleNamespace(asset="JETTON", amount=0, amount_asset=100000000, jetton_master=fake_master)
    assert not parse_payment_intent_transport_from_tx(tx=fake).check.ok
    official = SimpleNamespace(asset="JETTON", amount=0, amount_asset=1000000,
                               jetton_master=ton_assets.USDT_JETTON_MASTER_ADDRESS)
    assert parse_payment_intent_transport_from_tx(tx=official).decision.confirm_asset == "USDT"

def test_native_ton_intent_has_explicit_chain(monkeypatch):
    from app.services import payment_intents_service

    args = dict(
        to_address=ton_assets.EFHC_JETTON_MASTER_ADDRESS,
        payload="test-fixture",
        asset="TON",
        external_amount_atomic=1,
        valid_until=1800000000,
    )
    monkeypatch.setattr(payment_intents_service, "S", SimpleNamespace(TON_NETWORK="mainnet"))
    request = payment_intents_service.build_tonconnect_tx(**args)
    assert request["network"] == "-239"
    assert request["messages"][0]["amount"] == "1"
    for network in ("testnet", "-3", "unknown"):
        monkeypatch.setattr(payment_intents_service, "S", SimpleNamespace(TON_NETWORK=network))
        with pytest.raises(ValueError, match="TON_MAINNET_REQUIRED"):
            payment_intents_service.build_tonconnect_tx(**args)


def test_all_runtime_network_settings_are_mainnet_only():
    assert Settings(ENV="ci", _env_file=None).TON_NETWORK == "mainnet"
    for patch in (
        {"TON_NETWORK": "testnet"},
        {"VIP_NFT_NETWORK": "testnet"},
        {"TON_API_BASE_URL": "https://testnet.tonapi.io"},
        {"TON_API_BASE_URL": "https://testnet.toncenter.com/api/v" + "2"},
    ):
        with pytest.raises(ValueError, match="[Mm]ainnet"):
            Settings(ENV="ci", _env_file=None, **patch)


def test_existing_operational_env_defaults_are_loaded():
    settings = Settings(ENV="ci", _env_file=None)
    assert settings.ADS_SESSION_RATE_LIMIT_PER_MIN == 20
    assert settings.ACCESS_TOKEN_EXPIRE_MINUTES == 30
    assert settings.WEBAPP_INITDATA_TTL_SEC == 600
