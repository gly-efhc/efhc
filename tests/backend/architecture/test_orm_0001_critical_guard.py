"""The frozen clean release must not revive retired ranking storage."""

import importlib.util
import json
from pathlib import Path


def test_required_columns_present_and_retired_rank_score_absent(
    monkeypatch, tmp_path
):
    root = Path(__file__).resolve().parents[3]
    guard = root / "scripts" / "ops" / "routes" / "check_orm_0001_columns.py"
    spec = importlib.util.spec_from_file_location("orm_column_guard", guard)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    output = tmp_path / "guard.json"
    monkeypatch.setattr(module, "OUTPUT", output)

    assert module.main() == 0
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["all_required_present"]
    assert result["missing_model_columns"] == []
    assert result["missing_frozen_snapshot_columns"] == []
    assert result["unexpected_model_columns"] == []
    assert result["unexpected_frozen_snapshot_columns"] == []

    # Independently revive the removed physical column in both sources.
    models = module._model_columns()
    models["users"].add("rank_score_kwh")
    monkeypatch.setattr(module, "_model_columns", lambda: models)
    migration = module.MIGRATION.read_text(encoding="utf-8")
    marker = "sa.Column('rank_position',"
    assert migration.count(marker) == 1
    changed = migration.replace(
        marker,
        "sa.Column('rank_score_kwh', sa.Numeric(30, 8)),\n        "
        + marker,
    )
    candidate = tmp_path / module.MIGRATION.name
    candidate.write_text(changed, encoding="utf-8")
    monkeypatch.setattr(module, "MIGRATION", candidate)

    assert module.main() == 1
    result = json.loads(output.read_text(encoding="utf-8"))
    assert not result["all_required_present"]
    retired = ["efhc_core.users.rank_score_kwh"]
    assert result["unexpected_model_columns"] == retired
    assert result["unexpected_frozen_snapshot_columns"] == retired
