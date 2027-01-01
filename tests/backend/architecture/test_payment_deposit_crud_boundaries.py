"""Structural regression guard for the payment/deposit CRUD split."""
import ast
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3] / "backend" / "app"


def _read_calls(path):
    return [n for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]


@pytest.mark.parametrize("module", [
    "payment_intents_service", "payment_reconciliation_service", "efhc_deposits_service",
    "shop_prepayment_store", "shop_prepayment_external_pay", "shop_prepayment_external_row",
    "shop_submission_service",
])
def test_service_has_no_direct_persistence(module):
    calls = _read_calls(ROOT / "services" / f"{module}.py")
    assert not [n for n in calls
                if (isinstance(n.func.value, ast.Name) and n.func.value.id == "db"
                    or isinstance(n.func.value, ast.Attribute) and n.func.value.attr == "db")
                and n.func.attr in {"execute", "scalar", "scalars"}]


@pytest.mark.parametrize("module, count", [
    ("payment_intents", 11), ("payment_reconciliation", 9), ("efhc_deposits", 8),
    ("shop_prepayment", 10),
])
def test_crud_owns_queries_not_transactions(module, count):
    calls = _read_calls(ROOT / "crud" / f"{module}_crud.py")
    db_calls = [n.func.attr for n in calls
                if isinstance(n.func.value, ast.Name) and n.func.value.id == "db"]
    assert len([n for n in db_calls if n in {"execute", "scalar", "scalars"}]) == count
    assert not set(db_calls) & {"begin", "commit", "rollback", "flush"}
