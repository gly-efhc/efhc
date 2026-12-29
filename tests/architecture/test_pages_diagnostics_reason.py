"""Verify diagnostics never mislabel a real scanner or absent input."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / "frontend/src/reconstruction/ci_predeploy_diagnostics.py"
spec = importlib.util.spec_from_file_location("pages_diagnostics", SCRIPT)
assert spec and spec.loader
diagnostics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diagnostics)


class PagesDiagnosticsTests(unittest.TestCase):
    def test_executed_checks_ignore_absence_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            reason = "input missing"
            success = diagnostics.check(
                "success", [sys.executable, "-c", "print('ok')"],
                tmp, tmp, reason=reason,
            )
            self.assertEqual(success["status"], "PASS")
            self.assertEqual(success["reason"], "")
            failure = diagnostics.check(
                "failure", [sys.executable, "-c", "raise SystemExit(2)"],
                tmp, tmp, reason=reason,
            )
            self.assertEqual(failure["status"], "FAIL")
            self.assertEqual(failure["exit_code"], 2)
            self.assertIn("nonzero exit status", failure["reason"])
            missing = diagnostics.check("missing", None, tmp, tmp, reason=reason)
            self.assertEqual(missing["status"], "NOT_AVAILABLE")
            self.assertEqual(missing["reason"], reason)

    def test_missing_pytest_is_not_a_test_failure_or_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            with patch.object(diagnostics, "find_spec", return_value=None):
                row = diagnostics.check(
                    "missing-pytest", [sys.executable, "-m", "pytest"], tmp, tmp
                )
            self.assertEqual(row["status"], "TOOL_ERROR")
            self.assertIn("not installed", row["reason"])
            self.assertNotIn("exit_code", row)

    def test_missing_required_evidence_fails_but_private_scope_is_not_pass(self):
        for row in (
            {"status": "FAIL", "required": False},
            {"status": "TOOL_ERROR", "required": True},
            {"status": "NOT_AVAILABLE", "required": True},
        ):
            self.assertTrue(diagnostics.quality_failed([row]))
        self.assertFalse(diagnostics.quality_failed([
            {"status": "PASS", "required": True},
            {"status": "NOT_AVAILABLE", "required": False},
        ]))

    def test_native_backend_evidence_requires_exact_source(self):
        source_sha = "a" * 40
        repo = "gly-efhc/efhc"
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"GITHUB_SHA": source_sha, "GITHUB_REPOSITORY": repo},
        ):
            tmp = Path(directory)
            evidence = tmp / "native.json"
            self.assertEqual(diagnostics.native_backend_evidence(evidence, tmp)["status"], "FAIL")
            row = {
                "status": "PASS", "source_sha": source_sha, "repository": repo, "run_id": 1,
                "jobs": [{"name": name} for name in (
                    "Backend CI / isolated PostgreSQL",
                    "TEST adapter CI / isolated PostgreSQL",
                    "EFHC Core CI gate",
                )],
            }
            evidence.write_text(json.dumps(row))
            self.assertEqual(diagnostics.native_backend_evidence(evidence, tmp)["status"], "PASS")
            for invalid in ({**row, "source_sha": "b" * 40}, {**row, "jobs": []}):
                evidence.write_text(json.dumps(invalid))
                self.assertEqual(diagnostics.native_backend_evidence(evidence, tmp)["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
