"""The service layer delegates persistence to canonical CRUD modules."""
from __future__ import annotations

import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2] / "backend" / "app" / "services"
METHODS = frozenset({
    "execute", "scalar", "scalars", "get", "refresh", "add", "add_all",
    "delete", "merge", "stream", "stream_scalars", "bulk_save_objects",
})
RECEIVERS = frozenset({"db", "session", "self.db", "self.session"})


class ServicePersistenceBoundaries(unittest.TestCase):
    def test_all_service_files_delegate_direct_persistence(self):
        files = sorted(ROOT.rglob("*.py"))
        self.assertTrue(files, "Service source tree missing")
        violations = []
        for path in files:
            tree = ast.parse(path.read_bytes(), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                if node.func.attr in METHODS and ast.unparse(node.func.value) in RECEIVERS:
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {ast.unparse(node.func)}")
        print(f"Service persistence boundary: {len(files)} files; {len(violations)} direct calls")
        self.assertEqual(violations, [])

    def test_transaction_control_not_misclassified_as_persistence(self):
        self.assertTrue({"commit", "rollback", "begin", "begin_nested", "flush"}.isdisjoint(METHODS))


if __name__ == "__main__":
    unittest.main()
