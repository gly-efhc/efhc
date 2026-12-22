"""Verify diagnostics never mislabel a real scanner result as an absent input."""
import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "frontend/src/reconstruction/ci_predeploy_diagnostics.py"
spec = importlib.util.spec_from_file_location("pages_diagnostics", SCRIPT)
assert spec and spec.loader
diagnostics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diagnostics)


def test_executed_checks_ignore_absence_reason(tmp_path):
    reason = "input missing"
    success = diagnostics.check("success", [sys.executable, "-c", "print('ok')"], tmp_path, tmp_path, reason=reason)
    assert success["status"] == "PASS"
    assert success["reason"] == ""
    failure = diagnostics.check("failure", [sys.executable, "-c", "raise SystemExit(2)"], tmp_path, tmp_path, reason=reason)
    assert failure["status"] == "FAIL"
    assert failure["exit_code"] == 2
    assert "nonzero exit status" in failure["reason"]
    missing = diagnostics.check("missing", None, tmp_path, tmp_path, reason=reason)
    assert missing["status"] == "NOT_AVAILABLE"
    assert missing["reason"] == reason


def test_missing_pytest_is_not_a_test_failure_or_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostics, "find_spec", lambda _name: None)
    row = diagnostics.check("missing-pytest", [sys.executable, "-m", "pytest"], tmp_path, tmp_path)
    assert row["status"] == "TOOL_ERROR"
    assert "not installed" in row["reason"]
    assert "exit_code" not in row
