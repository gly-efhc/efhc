import ast
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class ApplicationAliasTests(unittest.TestCase):
    def test_retired_internal_names_are_absent(self):
        scopes = (
            ("backend/app", "*.py", re.compile(r"\bShopService\b")),
            (
                "frontend/src",
                "*.ts*",
                re.compile(
                    r"\b(?:TonConnectMessage|TonConnectTx|faqRuCatalog|GLOBAL_THEME_SLOT_MATRIX|"
                    r"THEME_PAGE_REGISTRY|dashboardRequiredStates|TelegramSessionLoginResponse)\b"
                ),
            ),
        )
        unexpected = []
        for directory, glob, identifiers in scopes:
            for path in (ROOT / directory).rglob(glob):
                if path.is_file():
                    for line, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                        if hit := identifiers.search(text):
                            unexpected.append(f"{path.relative_to(ROOT)}:{line}: {hit.group()}")
        self.assertEqual(unexpected, [])

    def test_canonical_shop_and_wallet_types_are_present(self):
        shop = (ROOT / "backend/app/services/shop_service.py").read_text(encoding="utf-8")
        ton = (ROOT / "frontend/src/lib/ton/tx.ts").read_text(encoding="utf-8")
        self.assertIn("class ShopFacade(ShopContract):", shop)
        self.assertIn("export type TonWalletRawTransaction", ton)
        self.assertIn("export type TonWalletMessage", ton)

    def test_redundant_internal_aliases_are_absent_at_their_former_sources(self):
        # Guard only the retired internal identifiers, not public compatibility
        # imports, protocol/header aliases, historical records, or SQL aliases.
        scopes = (
            ("backend/app/bot/handlers/start_handlers.py", ("_ENTRY_BANNER_PATH",)),
            ("backend/app/crud/journal_export_crud.py", ("_CHECKPOINT",)),
            ("backend/app/crud/panels_crud.py", ("DEFAULT_PANEL_LIFETIME_DAYS",)),
            ("backend/app/crud/temporal_energy_projection.py", ("_RANK_PROJECTION_CTES",)),
            ("backend/app/services/admin/admin_stats_service.py", ("SCHEMA_REF",)),
            ("backend/app/utils.py", ("_DECIMALS_DEFAULT", "_DECIMAL_STEP_8")),
            ("frontend/src/components/dashboard/DashboardFilters.tsx", ("DashboardFilterMode", "DashboardVariableBarProps")),
            ("frontend/src/components/dashboard/DashboardToolbar.tsx", ("DashboardToolbarMode",)),
            ("frontend/src/components/dashboard/MiniCharts.tsx", ("DashboardMiniChartTone",)),
            ("frontend/src/components/dashboard/ProgressSystem.tsx", ("DashboardProgressTone",)),
            ("frontend/src/features/tutorial/TutorialHost.tsx", ("Viewport",)),
            ("frontend/src/pages/admin/bank.tsx", ("OverviewResponse",)),
            ("frontend/src/pages/admin/referrals.tsx", ("SummaryItem",)),
        )
        unexpected = []
        for path, identifiers in scopes:
            contents = (ROOT / path).read_text(encoding="utf-8")
            for name in identifiers:
                if re.search(rf"\b{re.escape(name)}\b", contents):
                    unexpected.append(f"{path}: {name}")
        self.assertEqual(unexpected, [])

    def test_legacy_app_facade_keeps_single_runtime_owner(self):
        source = (ROOT / "backend/app/__init__.py").read_text(encoding="utf-8")
        module = ast.parse(source)
        functions = [
            node for node in module.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        self.assertEqual([node.name for node in functions], ["create_app"])
        facade = functions[0]
        imported = next(node for node in facade.body if isinstance(node, ast.ImportFrom))
        self.assertEqual((imported.level, imported.module), (1, "main"))
        self.assertEqual(
            [(alias.name, alias.asname) for alias in imported.names],
            [("app", "main_app")],
        )
        self.assertIsInstance(facade.body[-1], ast.Return)
        self.assertEqual(facade.body[-1].value.id, "main_app")
        self.assertNotIn("from .db import", source)
