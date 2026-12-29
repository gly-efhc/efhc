"""Persistence boundary for administrative panel lifecycle and outcome services."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3] / "backend" / "app"


@pytest.mark.parametrize("module", [
    "admin/admin_panels_service",
    "admin/admin_panels_read_service",
    "outcome_service",
])
def test_no_direct_session_persistence(module):
    tree = ast.parse((ROOT / "services" / f"{module}.py").read_text(encoding="utf-8"))
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "db"
                and n.func.attr in {"execute", "scalar", "scalars", "get", "refresh", "add", "delete"}]
