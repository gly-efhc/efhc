"""Mainnet-only configuration; no automated real funds or Testnet transport."""
from __future__ import annotations

import unittest

from demo_backend.config import DemoConfig, DemoConfigurationError

_HOST = "ep-proud-queen-bjqoiox6.c-3.eu-west-2.aws.neon.tech"
_DSN = f"postgresql://test-user:nonsecret@{_HOST}/neondb?sslmode=require"
_ENV = {
    "DEMO_DATASET": "genesis",
    "TON_NETWORK": "mainnet",
    "TON_API_BASE_URL": "https://tonapi.io",
    "ALLOW_REAL_FUNDS": "false",
    "RUN_EMBEDDED_TON_AGENT": "false",
    "EFHC_DEMO_ENABLED": "1",
    "ENV": "local",
    "DEMO_DATABASE_URL": _DSN,
    "DATABASE_URL": _DSN,
    "DEMO_NEON_HOST": _HOST,
    "DEMO_OPERATOR_PASSWORD": "dummy-operator-only-test-password",
    "DEMO_INITIAL_GLOBAL_ID": "0000003001",
}


class MainnetPolicyTests(unittest.TestCase):
    def test_mainnet_config_with_no_automated_external_funds(self):
        self.assertTrue(DemoConfig.from_env(dict(_ENV)).genesis_mode)
        self.assertTrue(DemoConfig.from_env({**_ENV, "TON_NETWORK": ""}).genesis_mode)

    def test_legacy_testnet_transport_rejected(self):
        for patch in (
            {"EFHC_DEMO_REAL_TESTNET": "1"},
            {"EFHC_DEMO_REAL_TESTNET": "true", "TON_NETWORK": "testnet"},
            {"TON_NETWORK": "testnet"},
            {"TON_NETWORK": "-3"},
            {"TON_NETWORK": "unknown"},
            {"TON_API_BASE_URL": "https://testnet.tonapi.io"},
            {"TON_API_BASE_URL": "https://testnet.toncenter.com/v2"},
            {"TON_API_BASE_URL": "https://testnet.tonapi.io.evil.example"},
            {"TON_API_BASE_URL": "http://tonapi.io"},
            {"TON_API_BASE_URL": "https://secret@tonapi.io"},
        ):
            with self.subTest(patch=patch), self.assertRaises(DemoConfigurationError):
                DemoConfig.from_env({**_ENV, **patch})

    def test_real_funds_and_automatic_agent_are_denied(self):
        for patch in (
            {"ALLOW_REAL_FUNDS": "true"},
            {"ALLOW_REAL_FUNDS": "1"},
            {"RUN_EMBEDDED_TON_AGENT": "yes"},
            {"DEMO_DATASET": "legacy", "EFHC_DEMO_REAL_TESTNET": "1"},
        ):
            with self.subTest(patch=patch), self.assertRaises(DemoConfigurationError):
                DemoConfig.from_env({**_ENV, **patch})

    def test_demo_database_scope_unchanged(self):
        pooler = "ep-proud-queen-bjqoiox6-pooler.c-3.eu-west-2.aws.neon.tech"

        def config_for(host):
            url = _DSN.replace(_HOST, host)
            return DemoConfig.from_env({
                **_ENV, "DEMO_NEON_HOST": host,
                "DEMO_DATABASE_URL": url, "DATABASE_URL": url,
            })

        self.assertEqual(config_for(pooler).neon_host, pooler)
        for host in (
            "ep-weathered-heart-zak4zgp6.c-2.eu-west-2.aws.neon.tech",
            pooler.replace(".c-3.", ".c-2."),
            _HOST + ".invalid",
        ):
            with self.subTest(host=host), self.assertRaises(DemoConfigurationError):
                config_for(host)


if __name__ == "__main__":
    unittest.main()
