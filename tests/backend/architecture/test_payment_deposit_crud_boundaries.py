"""Structural regression guard for the payment/deposit CRUD split."""
import ast
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3] / "backend" / "app"


def _read_calls(path):
    return [n for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]


@pytest.mark.parametrize("module", ["payment_intents", "payment_reconciliation", "efhc_deposits"])
def test_service_has_no_direct_persistence(module):
    calls = _read_calls(ROOT / "services" / f"{module}_service.py")
    assert not [n for n in calls
                if isinstance(n.func.value, ast.Name) and n.func.value.id == "db"
                and n.func.attr in {"execute", "scalar", "scalars"}]


@pytest.mark.parametrize("module, count", [
    ("payment_intents", 9), ("payment_reconciliation", 9), ("efhc_deposits", 8),
])
def test_crud_owns_queries_not_transactions(module, count):
    calls = _read_calls(ROOT / "crud" / f"{module}_crud.py")
    db_calls = [n.func.attr for n in calls
                if isinstance(n.func.value, ast.Name) and n.func.value.id == "db"]
    assert len([n for n in db_calls if n in {"execute", "scalar", "scalars"}]) == count
    assert not set(db_calls) & {"begin", "commit", "rollback", "flush"}
