"""Structural regressions for reporting, ADS reads and admin persistence."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3] / "backend" / "app"
METHODS = {"execute", "scalar", "scalars", "get", "refresh", "add", "delete"}


def _db_calls(path):
    return [n.func.attr for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and isinstance(n.func.value, ast.Name) and n.func.value.id == "db"]


@pytest.mark.parametrize("module", ["reports_service","ads/analytics_service","ads/config_service","ads/revenue_optimizer","admin/admin_vip_nft_service","admin/admin_sale_packages_service","admin/admin_templates_service","admin/admin_log_export_service"])
def test_service_persistence_boundary(module):
    assert not METHODS.intersection(_db_calls(ROOT / "services" / f"{module}.py"))


@pytest.mark.parametrize("module,count", [["reports_crud",18],["ads_analytics_crud",7],["ads_config_crud",2],["admin/admin_vip_nft_crud",3],["admin/admin_sale_packages_crud",4],["admin/admin_templates_crud",3],["admin/admin_log_export_crud",2]])
def test_crud_owns_persistence_not_transactions(module, count):
    calls = _db_calls(ROOT / "crud" / f"{module}.py")
    assert sum(c in METHODS for c in calls) == count
    assert not {"begin", "commit", "rollback", "flush"}.intersection(calls)
