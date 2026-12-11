import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/ci"))
from select_ci_lanes import select_paths, outputs, BACKEND_LANES, FLAGS, MANUAL


class CiImpactTests(unittest.TestCase):
    def test_referrals_only_does_not_start_shop_wallet_or_database(self):
        flags, lanes = select_paths(["frontend/src/components/referrals/ReferralRoster.tsx"])
        self.assertEqual(flags, {"frontend"})
        self.assertFalse(lanes)

    def test_other_isolated_routes_are_frontend_only(self):
        for name in ("ranks", "support", "tasks", "ads", "faq"):
            flags, lanes = select_paths([f"frontend/src/pages/{name}.tsx"])
            self.assertEqual(flags, {"frontend"})
            self.assertFalse(lanes)

    def test_dedicated_backend_test_changes_start_only_their_lane(self):
        for path, expected in (
            ("tests/backend/identity/test_auth_context_contracts.py", "Identity"),
            ("tests/backend/scheduler/test_scheduler_config_runtime.py", "Scheduler"),
            ("tests/integration/test_exact_efhc_d8_postgresql.py", "Financial"),
            ("tests/integration/test_ton_provider_progress_postgresql.py", "TON"),
            ("tests/integration/test_shop_prepayment_postgresql.py", "Shop"),
            ("tests/backend/test_adapter/test_sessions.py", "TEST adapter"),
        ):
            flags, lanes = select_paths([path])
            self.assertFalse(flags)
            self.assertEqual(lanes, {expected})

    def test_shared_test_fixture_does_not_narrow_qualification(self):
        flags, lanes = select_paths(["tests/integration/conftest.py"])
        self.assertFalse(flags)
        self.assertEqual(lanes, set(BACKEND_LANES))

    def test_direct_shop_and_shared_frontend_are_qualified(self):
        for path in ("frontend/src/features/browser-shop/BrowserShopPage.tsx",
                     "frontend/src/lib/telegram.ts", "frontend/src/pages/_app.tsx",
                     "frontend/src/styles/globals.css", "frontend/package-lock.json"):
            with self.subTest(path=path):
                flags, lanes = select_paths([path])
                self.assertEqual(flags, set(FLAGS))
                self.assertFalse(lanes)

    def test_shared_and_unknown_fail_broad(self):
        for paths in ([], ["contracts/unknown.json"], [".github/workflows/shop-native.yml"]):
            flags, lanes = select_paths(paths)
            self.assertEqual(flags, set(FLAGS))
            self.assertEqual(lanes, set(BACKEND_LANES))

    def test_backend_critical_coverage_not_narrowed(self):
        flags, lanes = select_paths(["backend/app/services/shop_service.py"])
        self.assertEqual(flags, set(FLAGS))
        self.assertEqual(lanes, set(BACKEND_LANES))

    def test_manual_full_and_domain_scopes(self):
        self.assertEqual(MANUAL["full"], (FLAGS, BACKEND_LANES))
        self.assertEqual(MANUAL["finance"][1], ("Financial",))
        self.assertEqual(outputs({"frontend"}, set(), "auto")["backend_matrix"], "[]")

    def test_combined_change_unions_impact(self):
        flags, lanes = select_paths(["frontend/src/pages/referrals.tsx", "backend/app/identity/auth_context.py"])
        self.assertEqual(flags, set(FLAGS))
        self.assertEqual(lanes, set(BACKEND_LANES))
