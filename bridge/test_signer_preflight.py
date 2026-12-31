"""Synthetic signer runtime preflight; no production materials."""
import unittest
from unittest.mock import patch
from bridge.signer_preflight import preflight


class SignerPreflightTest(unittest.TestCase):
    def test_disposable_preflight(self):
        self.assertEqual(preflight(), "BRIDGE_SIGNER_PREFLIGHT_PASS")

    def test_missing_tool_fails_closed(self):
        with patch("bridge.signer_preflight.subprocess.run", side_effect=OSError):
            self.assertEqual(preflight(), "BRIDGE_SIGNER_PREFLIGHT_UNAVAILABLE")
