from __future__ import annotations

import copy
import importlib.util
import os
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "verify_native_full_evidence",
    ROOT / "scripts/ci/verify_native_full_evidence.py",
)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
SHA = "a" * 40
REPO = "gly-efhc/efhc"


def fixture():
    run = {
        "id": 101, "run_attempt": 1, "head_sha": SHA,
        "status": "completed", "conclusion": "success",
        "name": MODULE.WORKFLOW_NAME, "path": MODULE.WORKFLOW_PATH,
        "event": "workflow_dispatch",
        "repository": {"full_name": REPO},
        "head_repository": {"full_name": REPO},
    }
    jobs = [
        {
            "id": i + 1, "name": name, "head_sha": SHA,
            "status": "completed", "conclusion": "success",
            "steps": [
                {"name": step, "status": "completed", "conclusion": "success"}
                for step in steps
            ],
        }
        for i, (name, steps) in enumerate(MODULE.REQUIRED_STEPS.items())
    ]
    return run, jobs


class NativeFullEvidenceTests(unittest.TestCase):
    def test_full_same_source_evidence_passes(self):
        run, jobs = fixture()
        evidence = MODULE.select_evidence([run], lambda _: jobs, REPO, SHA)
        self.assertEqual(evidence["status"], "PASS")
        self.assertEqual(evidence["run_id"], 101)
        self.assertEqual(len(evidence["jobs"]), 12)

    def test_empty_stale_or_fork_run_never_passes(self):
        run, jobs = fixture()
        for candidate in (
            [],
            [{**run, "head_sha": "b" * 40}],
            [{**run, "head_repository": {"full_name": "other/repo"}}],
            [{**run, "conclusion": "failure"}],
        ):
            with self.subTest(candidate=candidate):
                evidence = MODULE.select_evidence(candidate, lambda _: jobs, REPO, SHA)
                self.assertEqual(evidence["status"], "FAIL")

    def test_selected_subset_bad_job_or_skipped_required_step_fails(self):
        run, jobs = fixture()
        for broken in (
            [job for job in jobs if job["name"] != "Backend CI / isolated PostgreSQL"],
            [{**job, "conclusion": "skipped"} if job["name"] == "TEST adapter CI / isolated PostgreSQL" else job for job in jobs],
            [{**job, "head_sha": "b" * 40} if job["name"] == "Backend CI / isolated PostgreSQL" else job for job in jobs],
        ):
            self.assertEqual(
                MODULE.select_evidence([run], lambda _: broken, REPO, SHA)["status"],
                "FAIL",
            )
        changed = copy.deepcopy(jobs)
        backend = next(job for job in changed if job["name"] == "Backend CI / isolated PostgreSQL")
        backend["steps"][-1]["conclusion"] = "skipped"
        self.assertEqual(
            MODULE.select_evidence([run], lambda _: changed, REPO, SHA)["status"],
            "FAIL",
        )


    def test_explicit_pages_gate_executes_only_after_all_diagnostics(self):
        workflow = (ROOT / ".github/workflows/efhc-pages.yml").read_text()
        start = workflow.index("      - name: Gate explicit full review")
        end = workflow.index("      - name: Summarize pre-deploy diagnostics", start)
        block = workflow[start:end]
        self.assertIn("always() && inputs.full_review == true", block)
        self.assertLess(workflow.index("      - name: Require rendered USER recovery"), start)
        self.assertLess(end, workflow.index("      - name: Upload pre-deploy diagnostic logs"))
        start_py = block.index("          import json, os")
        end_py = block.index("          PY", start_py)
        gate = textwrap.dedent(block[start_py:end_py])
        checks = (
            "SOURCE_REVIEW", "SCANNER_TOOLS", "NATIVE_BACKEND", "PREBUILD",
            "REGRESSIONS", "POSTBUILD", "BROWSER", "RENDERED",
        )
        all_pass = {"EFHC_" + name: "success" for name in checks}
        with patch.dict(os.environ, all_pass):
            exec(gate, {})
        with patch.dict(os.environ, {**all_pass, "EFHC_NATIVE_BACKEND": "skipped"}):
            with self.assertRaises(SystemExit):
                exec(gate, {})
        self.assertIn(
            "inputs.full_review != true || needs.build.outputs.full_review_gate == 'success'",
            workflow,
        )


if __name__ == "__main__":
    unittest.main()
