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

    def test_crud_never_owns_root_transaction(self):
        files = sorted((ROOT / "crud").rglob("*.py"))
        self.assertTrue(files)
        violations = []
        savepoints = 0
        forbidden = ("app.services", "app.routes", "app.scheduler", "app.bot")
        for path in files:
            for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
                for name in imports(node):
                    if any(name == f or name.startswith(f + ".") for f in forbidden):
                        violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {name}")
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if ast.unparse(node.func.value) in RECEIVERS:
                        if node.func.attr in {"commit", "rollback", "begin"}:
                            violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {ast.unparse(node.func)}")
                        elif node.func.attr == "begin_nested":
                            savepoints += 1
        print(f"crud: {len(files)} files; {len(violations)} forbidden edges/root controls; {savepoints} local savepoints")
        self.assertEqual(violations, [])


    def test_identity_owner_persistence_boundary(self):
        modules = (
            "financial_owner", "nonfinancial_owner", "financial_write_owner",
            "telegram_channel", "idempotency_readthrough",
            "financial_read_dependency", "nonfinancial_read_dependency",
        )
        violations = []
        for module in modules:
            path = ROOT / "identity" / (module + ".py")
            tree = ast.parse(path.read_bytes(), filename=str(path))
            for node in ast.walk(tree):
                for name in imports(node):
                    if any(name == f or name.startswith(f + ".") for f in (
                        "app.deps", "app.models", "sqlalchemy.sql",
                    )):
                        violations.append(f"{module}:{node.lineno}: {name}")
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if ast.unparse(node.func.value) in RECEIVERS and node.func.attr in (
                        METHODS | {"flush", "commit", "rollback", "begin", "begin_nested"}
                    ):
                        violations.append(f"{module}:{node.lineno}: {ast.unparse(node.func)}")
        print(f"identity owner: {len(modules)} files; {len(violations)} prohibited edges/calls")
        self.assertEqual(violations, [])
 

    def test_identity_registration_and_resolver_persistence_boundary(self):
        modules = (
            "account_registration", "identity_resolver", "auth_runtime_services",
            "ton_account_registration", "telegram_auth_session", "ton_auth_session",
        )
        violations = []
        for module in modules:
            path = ROOT / "identity" / (module + ".py")
            tree = ast.parse(path.read_bytes(), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if ast.unparse(node.func.value) in RECEIVERS and node.func.attr in (
                        METHODS | {"flush", "commit", "rollback"}
                    ):
                        violations.append(f"{module}:{node.lineno}: {ast.unparse(node.func)}")
        print(f"identity registration/resolver: {len(modules)} files; {len(violations)} direct persistence/root-finalization calls")
        self.assertEqual(violations, [])


    def test_identity_package_direct_persistence(self):
        files = sorted((ROOT / "identity").rglob("*.py"))
        self.assertTrue(files)
        violations = []
        for path in files:
            for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if ast.unparse(node.func.value) in RECEIVERS and node.func.attr in (
                        METHODS | {"flush", "commit", "rollback"}
                    ):
                        violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {ast.unparse(node.func)}")
        print(f"identity package: {len(files)} files; {len(violations)} direct persistence/root-finalization calls")
        self.assertEqual(violations, [])

    def test_core_domain_deps_direct_persistence(self):
        files = sorted((ROOT / "core").rglob("*.py")) + sorted((ROOT / "domain").rglob("*.py")) + [ROOT / "deps.py"]
        violations = []
        for path in files:
            for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if ast.unparse(node.func.value) in RECEIVERS and node.func.attr in METHODS | {"flush"}:
                        violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {ast.unparse(node.func)}")
                if path.is_relative_to(ROOT / "domain"):
                    for name in imports(node):
                        if any(name == f or name.startswith(f + ".") for f in (
                            "app.crud", "app.models", "app.services", "app.routes", "app.deps",
                            "app.core", "app.integrations", "app.identity", "sqlalchemy", "fastapi",
                        )):
                            violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {name}")
        print(f"core/domain/deps: {len(files)} files; {len(violations)} direct persistence/domain edge violations")
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
