"""Protected installer ENV generation with synthetic files only."""
import importlib.util
from pathlib import Path

import pytest

path = (
    Path(__file__).resolve().parents[3]
    / "scripts/release/credential_env.py"
)
spec = importlib.util.spec_from_file_location("credential_env", path)
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_new_master_generated_and_existing_env_unchanged(tmp_path):
    source = tmp_path / "source.env"
    target = tmp_path / "target.env"
    second = tmp_path / "second.env"
    original = b"TON_API_KEY='synthetic-existing'\n"
    source.write_bytes(original)
    source.chmod(0o600)
    module.prepare(source, target)
    assert source.read_bytes() == original
    assert target.stat().st_mode & 0o777 == 0o600
    _, _, master = module.configuration(target.read_text())
    assert len(master) == 44
    module.prepare(target, second)
    assert second.read_bytes() == target.read_bytes()


def test_duplicate_and_invalid_master_fail_without_destination(tmp_path):
    source = tmp_path / "source.env"
    output = tmp_path / "target.env"
    source.write_text(f"{module.KEY}=bad\n{module.KEY}=\n")
    source.chmod(0o600)
    with pytest.raises(ValueError):
        module.prepare(source, output)
    assert not output.exists()
    source.write_text(f"{module.KEY}=invalid\n")
    with pytest.raises(ValueError):
        module.prepare(source, output)
    assert not output.exists()


def test_production_bootstraps_without_provider_keys():
    from app.core.config_core import Settings

    values = {
        "ENV": "prod",
        "AUTH_PROVIDER_FLAGS": {"telegram": True, "ton": True},
        "AUTH_PROVIDER_TEST_FLAGS": {},
        "TON_NETWORK": "mainnet",
        "TON_MAIN_WALLET": "0:" + "a" * 64,
        "TON_API_KEY": "",
        "TONCENTER_API_KEY": "",
        "SECRET_KEY": "a" * 32,
        "CRON_SECRET": "b" * 32,
        "TELEGRAM_WEBHOOK_SECRET": "fixture",
        "ADS_TEST_MODE": False,
    }
    settings = Settings(_env_file=None, **values)
    assert settings.env_normalized == "prod"
    assert settings.TON_API_KEY == ""
    assert settings.TONCENTER_API_KEY == ""
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(_env_file=None, **{**values, "SECRET_KEY": ""})
    with pytest.raises(ValueError, match="TON_MAIN_WALLET"):
        Settings(_env_file=None, **{**values, "TON_MAIN_WALLET": ""})
