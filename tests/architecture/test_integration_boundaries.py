"""ADS integration must depend on neutral provider contracts."""
from pathlib import Path
import ast
import unittest

ROOT = Path(__file__).resolve().parents[2] / "backend" / "app"


class IntegrationBoundaries(unittest.TestCase):
    def test_no_integration_imports_service(self):
        violations = []
        paths = sorted((ROOT / "integrations").rglob("*.py"))
        for path in paths:
            for node in ast.walk(ast.parse(path.read_bytes())):
                names = ([node.module or ""] if isinstance(node, ast.ImportFrom)
                         else [item.name for item in node.names] if isinstance(node, ast.Import)
                         else [])
                if isinstance(node, ast.ImportFrom) and node.module == "app":
                    names.extend("app." + item.name for item in node.names)
                if any(name == "app.services" or name.startswith("app.services.") for name in names):
                    violations.append(str(path.relative_to(ROOT)))
        self.assertTrue(paths)
        self.assertEqual(violations, [])
        print(f"Integration boundaries: {len(paths)} files; 0 service imports")


    def test_ton_sdk_uses_neutral_provider_contract(self):
        paths = sorted((ROOT / "integrations").glob("ton_sdk_*.py"))
        self.assertTrue(paths)
        violations = []
        for path in paths:
            for node in ast.walk(ast.parse(path.read_bytes())):
                names = ([node.module or ""] if isinstance(node, ast.ImportFrom)
                         else [item.name for item in node.names] if isinstance(node, ast.Import)
                         else [])
                if isinstance(node, ast.ImportFrom) and node.module == "app":
                    names.extend("app." + item.name for item in node.names)
                if any(name == "app.scheduler" or name.startswith("app.scheduler.") for name in names):
                    violations.append(str(path.relative_to(ROOT)))
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
