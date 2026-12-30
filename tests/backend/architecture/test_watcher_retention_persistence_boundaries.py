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


def test_retention_scheduler_is_only_a_service_adapter():
    tree = ast.parse((ROOT / "scheduler" / "financial_retention.py").read_text(encoding="utf-8"))
    assert not [node for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
                and (node.module or "").startswith(("sqlalchemy", "app.crud", "app.core.database_core"))]
    assert not [node for node in ast.walk(tree)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"execute", "connect", "commit", "rollback"}]


def test_daily_retention_cannot_call_history_delete():
    source = ROOT / "services" / "financial_retention_service.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    routine = next(
        node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "run_simple_financial_retention"
    )
    calls = {
        node.func.id
        for node in ast.walk(routine)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
    }
    assert "expire_stale_pending_withdrawals" in calls
    assert "cleanup_replay_and_idempotency_bounded" in calls
    assert not calls.intersection({
        "delete_financial_history_bounded", "_delete_history_batch",
        "delete_history_batch",
    })
