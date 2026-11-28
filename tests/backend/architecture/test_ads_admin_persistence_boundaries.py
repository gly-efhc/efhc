"""ADS and admin persistence boundaries."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3] / "backend" / "app"
METHODS = {"execute", "scalar", "scalars", "get", "refresh", "add", "delete"}


def _db_calls(path):
    return [n.func.attr for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and isinstance(n.func.value, ast.Name) and n.func.value.id == "db"]


@pytest.mark.parametrize("module", ["ads/ad_manager","admin/admin_ads_service","admin/admin_notifications","admin/admin_logging"])
def test_service_persistence_boundary(module):
    assert not METHODS.intersection(_db_calls(ROOT / "services" / f"{module}.py"))


@pytest.mark.parametrize("module,count", [["ads_manager_crud",17],["admin/admin_ads_crud",3],["admin/admin_notifications_crud",1],["admin/admin_logging_crud",2]])
def test_crud_owns_persistence_not_transactions(module, count):
    calls = _db_calls(ROOT / "crud" / f"{module}.py")
    assert sum(c in METHODS for c in calls) == count
    assert not {"begin", "begin_nested", "commit", "rollback", "flush"}.intersection(calls)
