"""Watcher, retention and admin CRUD placement boundaries."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3] / "backend" / "app"


@pytest.mark.parametrize("module", ["watcher_service","financial_retention_service","admin/admincommoncrud"])
def test_service_has_no_direct_persistence(module):
    tree = ast.parse((ROOT / "services" / f"{module}.py").read_text(encoding="utf-8"))
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "db"
                and n.func.attr in {"execute", "scalar", "scalars", "get", "refresh", "add", "delete"}]


def test_common_crud_compatibility_identity():
    from app.crud.admin.admin_common_crud import AdminCommonCrud, Page
    from app.services.admin.admincommoncrud import AdminCommonCrud as OldCrud, Page as OldPage
    assert AdminCommonCrud is OldCrud
    assert Page is OldPage
