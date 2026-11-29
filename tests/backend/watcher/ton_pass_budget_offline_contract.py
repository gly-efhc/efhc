"""Offline contract for the real dependency-free TON pass modules.

Run as an isolated script (python -I ...). Only the top-level app package
initializer is bypassed, because it imports FastAPI. No SDK/network/DB
calls; actual schedule, pagination, address and evidence code is imported.
This is not a substitute for SDK/Watcher/PostgreSQL qualification.
"""
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock

app_path = Path(__file__).resolve().parents[3] / "backend" / "app"
if __name__ == "__main__":
    package = ModuleType("app")
    package.__path__ = [str(app_path)]
    sys.modules["app"] = package

from app.scheduler.ton_provider_schedule import (
    ProviderPassBudget, RequestAdmissionClosed, ProviderProgress,
    PHASE_SEC, PERIOD_SEC, REQUEST_ADMISSION_SEC, PASS_WARNING_SEC, PHASE_RESERVE_SEC,
)
from app.integrations.ton_sdk_provider_pass import run_provider_pass
from app.integrations.ton_sdk_pagination import scan_tonapi, scan_toncenter


class TonPassBudgetOffline(unittest.IsolatedAsyncioTestCase):
    def test_canonical_constants_and_admission(self):
        self.assertEqual((PERIOD_SEC, PHASE_SEC["toncenter"]), (1800, 900))
        self.assertEqual((REQUEST_ADMISSION_SEC, PASS_WARNING_SEC, PHASE_RESERVE_SEC),
                         (780, 840, 120))
        for seconds in (779, 779.999, 780, 781, 840, 841, 900):
            with self.subTest(seconds=seconds):
                budget = ProviderPassBudget(100.0, lambda: 100 + seconds)
                self.assertEqual(budget.admission_open, seconds < 780)
                if seconds >= 780:
                    with self.assertRaises(RequestAdmissionClosed):
                        budget.require_admission()

    async def test_cutoff_before_first_page_is_partial_not_error(self):
        for provider in ("tonapi", "toncenter"):
            with self.subTest(provider=provider):
                fetch = AsyncMock(side_effect=RequestAdmissionClosed())
                if provider == "tonapi":
                    scan = await scan_tonapi(fetch, jetton=False, since_utime=100,
                                             limit=1, max_pages=2)
                else:
                    scan = await scan_toncenter(fetch, jetton=False, start_utime=100,
                                                end_utime=200, limit=1, max_pages=2)
                self.assertFalse(scan.exhausted)
                self.assertEqual(scan.reason, "admission_cutoff")
                self.assertEqual(scan.records, ())
                self.assertIsNone(scan.next_before_lt)

    async def test_inflight_response_survives_budget_and_blocks_next_request(self):
        for provider in ("tonapi", "toncenter"):
            with self.subTest(provider=provider):
                now = [779.0]
                async def fetch(*args, **kwargs):
                    now[0] = 841.0
                    return {"transactions": [{"lt": 12, "utime": 110,
                                              "now": 110, "hash": "a"}]}
                native = AsyncMock(side_effect=fetch)
                reader = SimpleNamespace(
                    masterchain_head=AsyncMock(return_value={}),
                    jetton_wallet=AsyncMock(return_value={}),
                    native_page=native, jetton_page=AsyncMock(),
                    trace_by_transaction=AsyncMock(),
                )
                result = await run_provider_pass(
                    reader, provider=provider, network="mainnet", wallet="0:" + "a"*64,
                    masters={"EFHC": "0:" + "b"*64, "USDT": "0:" + "c"*64},
                    progress={"native": ProviderProgress(100, 200),
                              "jetton": ProviderProgress(100, 200)},
                    limit=1, max_pages=3, budget=ProviderPassBudget(0, lambda: now[0]),
                )
                self.assertTrue(result.admission_closed)
                self.assertFalse(result.complete_scan)
                self.assertEqual(result.scans["native"].reason, "admission_cutoff")
                self.assertEqual(len(result.scans["native"].records), 1)
                self.assertEqual(result.observations[0]["reason"], "admission_cutoff")
                self.assertIsNone(result.scans["native"].next_before_lt)
                native.assert_awaited_once()
                reader.jetton_page.assert_not_awaited()
                reader.trace_by_transaction.assert_not_awaited()
                payload = result.diagnostic_payload(slot=1800, network="mainnet",
                                                    wallet="0:" + "a"*64)
                self.assertFalse(payload["coverage_proven"])
                self.assertFalse(payload["settlement_allowed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
