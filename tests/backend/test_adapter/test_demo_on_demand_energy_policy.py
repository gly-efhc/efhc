"""TEST runtime must not spawn global accrual on startup."""
import ast
from pathlib import Path
import unittest


class OnDemandEnergyPolicyTests(unittest.TestCase):
    def test_lifespan_has_no_background_energy_task(self):
        root = Path(__file__).resolve().parents[3]
        path = root / "environments/test/demo_backend/asgi.py"
        source = ast.parse(path.read_text(encoding="utf-8"))
        lifespan = next(
            node for node in source.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "_demo_lifespan"
        )
        self.assertFalse(any(
            isinstance(node, ast.ImportFrom) and node.module == "demo_backend.scheduler"
            for node in ast.walk(source)
        ))
        self.assertFalse(any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "create_task"
            for node in ast.walk(lifespan)
        ))
        self.assertTrue(any(isinstance(node, ast.Yield) for node in ast.walk(lifespan)))
