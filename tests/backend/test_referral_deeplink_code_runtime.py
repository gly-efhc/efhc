import pytest
from app.core.config_core import Settings
from app.identity.account_registration import (
    normalize_referral_start_param,
)


def test_normalize_referral_start_param():
    assert normalize_referral_start_param(" ref_ABC123 ") == "ABC123"
    assert normalize_referral_start_param("ABC123") == "ABC123"
    assert normalize_referral_start_param("ref_") is None
    assert normalize_referral_start_param("bad code") is None

@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" @EFHC_GEME_bot ", "EFHC_GEME_bot"),
        ("Other_Example_bot", "Other_Example_bot"),
        ("", ""),
        ("@EFHC_GEME_bot/other", ""),
        ("@@EFHC_GEME_bot", ""),
    ],
)
def test_referral_bot_username_is_read_from_environment(monkeypatch, raw, expected):
    monkeypatch.setenv("BOT_USERNAME", raw)
    assert Settings().BOT_USERNAME == expected
