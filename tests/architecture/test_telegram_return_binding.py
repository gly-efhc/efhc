"""Deployment return routing must not accept an unrelated Telegram bot."""
from pathlib import Path
import sys
import tempfile
import unittest

_RELEASE = Path(__file__).resolve().parents[2] / "scripts" / "release"
sys.path.insert(0, str(_RELEASE))
try:
    from deployment_preflight import telegram_mini_app_return_url, validate
finally:
    sys.path.pop(0)


class TelegramReturnBindingTests(unittest.TestCase):
    def test_verified_bot_and_short_name(self):
        for url in (
            "https://t.me/example_bot/energy",
            "https://t.me/EXAMPLE_BOT/energy?startapp=abc",
            "https://t.me/example_bot?startapp",
            "https://t.me/example_bot?startapp=command",
            "https://t.me/example_bot?startapp=command&mode=compact",
            "https://t.me/example_bot?mode=fullscreen&startapp",
        ):
            with self.subTest(url=url):
                self.assertTrue(telegram_mini_app_return_url(url, "example_bot"))
        for url in (
            "https://example.net",
            "https://t.me/other_bot/energy",
            "https://t.me/example_bot",
            "https://t.me/other_bot?startapp",
            "https://t.me/example_bot?start=ref",
            "https://t.me/example_bot?mode=compact",
            "https://t.me/example_bot?startapp&start=ref",
            "https://t.me/example_bot?startapp&startapp=abc",
            "https://t.me/example_bot/x",
            "https://t.me/example_bot/app/other",
            "https://t.me/example_bot/app%2fother",
            "https://t.me/example_bot/../example_bot/app",
            "https://t.me:443/example_bot/app",
            "http://t.me/example_bot/app",
            "https://user@t.me/example_bot/app",
            "https://t.me/example_bot/app#fragment",
        ):
            with self.subTest(url=url):
                self.assertFalse(telegram_mini_app_return_url(url, "example_bot"))

    def test_preflight_keeps_legacy_upgrade_compatible(self):
        base = {
            "ENV": "prod", "EFHC_DEPLOYMENT_MODE": "production",
            "APP_DOMAIN": "app.efhc.dev", "API_DOMAIN": "api.efhc.dev",
            "ACME_EMAIL": "fixture@example.net", "POSTGRES_DB": "db",
            "POSTGRES_USER": "db", "POSTGRES_PASSWORD": "fixture",
            "SECRET_KEY": "a" * 32, "CRON_SECRET": "b" * 32,
            "TELEGRAM_WEBHOOK_SECRET": "fixture",
            "BANK_EFHC": "100", "BANK_INITIAL_BALANCE_EFHC": "100",
            "BOT_USERNAME": "example_bot", "TELEGRAM_BOT_TOKEN": "123:fixture",
            "AUTH_PROVIDER_FLAGS": '{"telegram":true,"ton":true}',
            "TON_NETWORK": "mainnet", "TON_API_KEY": "fixture",
            "TON_MAIN_WALLET": "fixture", "TON_NFT_COLLECTION": "fixture",
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.env"
            for url in ("https://app.efhc.dev",
                        "https://t.me/example_bot/app",
                        "https://t.me/example_bot?startapp"):
                base["NEXT_PUBLIC_TWA_RETURN_URL"] = url
                path.write_text("".join(f"{key}='{val}'\n" for key, val in base.items()))
                self.assertEqual(validate(path), "production")
            # Production may commission before OWNER enters provider keys.
            base["NEXT_PUBLIC_TWA_RETURN_URL"] = "https://t.me/example_bot/app"
            for value in (None, ""):
                for key in ("TON_API_KEY", "TONCENTER_API_KEY"):
                    if value is None:
                        base.pop(key, None)
                    else:
                        base[key] = value
                path.write_text("".join(f"{key}='{val}'\n" for key, val in base.items()))
                self.assertEqual(validate(path), "production")
            base["TON_API_KEY"] = "placeholder"
            path.write_text("".join(f"{key}='{val}'\n" for key, val in base.items()))
            with self.assertRaisesRegex(ValueError, "TON_API_KEY"):
                validate(path)
            base.pop("TON_API_KEY")
            base["NEXT_PUBLIC_TWA_RETURN_URL"] = "https://t.me/other_bot/app"
            path.write_text("".join(f"{key}='{val}'\n" for key, val in base.items()))
            with self.assertRaisesRegex(ValueError, "NEXT_PUBLIC_TWA_RETURN_URL"):
                validate(path)


if __name__ == "__main__":
    unittest.main()
