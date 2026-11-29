"""Canonical layer boundaries for HTTP, workers, bot and ORM."""
from pathlib import Path
import ast
import unittest

ROOT = Path(__file__).resolve().parents[2] / "backend" / "app"
METHODS = {"execute", "scalar", "scalars", "get", "refresh", "add", "add_all",
           "delete", "merge", "stream", "stream_scalars", "bulk_save_objects"}
RECEIVERS = {"db", "session", "self.db", "self.session", "lock_db"}


def imports(node):
    if isinstance(node, ast.Import):
        return [item.name for item in node.names]
    if isinstance(node, ast.ImportFrom):
        if node.module == "app":
            return ["app." + item.name for item in node.names]
        return [node.module or ""]
    return []


class ApplicationLayerBoundaries(unittest.TestCase):
    def test_layer_directions(self):
        for layer, forbidden in {
            "routes": ("app.crud", "app.models", "app.database"),
            "scheduler": ("app.crud", "app.models", "app.database"),
            "bot": ("app.crud", "app.models", "app.database"),
            "models": ("app.services", "app.routes"),
        }.items():
            with self.subTest(layer=layer):
                files = sorted((ROOT / layer).rglob("*.py"))
                self.assertTrue(files)
                violations = []
                for path in files:
                    for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
                        for name in imports(node):
                            if any(name == f or name.startswith(f + ".") for f in forbidden):
                                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {name}")
                        if layer != "models" and isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                            if node.func.attr in METHODS and ast.unparse(node.func.value) in RECEIVERS:
                                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {ast.unparse(node.func)}")
                print(f"{layer}: {len(files)} files; {len(violations)} prohibited edges/calls")
                self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
