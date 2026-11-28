"""Ensure RBAC/account/order and prepared VIP persistence stays in CRUD."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3] / "backend" / "app"


@pytest.mark.parametrize("module", ["admin/admin_rbac","admin/admin_users_service","orders_service","shop_order_notifications_service","shop_prepared_vip_balance"])
def test_service_has_no_direct_persistence(module):
    tree = ast.parse((ROOT / "services" / f"{module}.py").read_text(encoding="utf-8"))
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id in {"db", "session"}
                and n.func.attr in {"execute", "scalar", "scalars", "get", "refresh", "add", "delete"}]
