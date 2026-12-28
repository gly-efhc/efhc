"""Detect vacuous Python test bodies; not a substitute for behavioral coverage."""

import ast
from pathlib import Path


def _empty_body(body: list[ast.stmt]) -> bool:
    statements = [
        statement for statement in body
        if not (isinstance(statement, ast.Expr)
                and isinstance(statement.value, ast.Constant))
    ]
    return not statements or all(
        isinstance(statement, ast.Pass)
        or (isinstance(statement, ast.Assert)
            and isinstance(statement.test, ast.Constant)
            and statement.test.value is True)
        for statement in statements
    )


def test_no_unconditional_smoke_passes():
    tests = Path(__file__).resolve().parents[2]
    assert tests.is_dir()
    empty = []
    for path in tests.rglob("test_*.py"):
        source = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(source):
            if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name.startswith("test_")
                    and _empty_body(node.body)):
                empty.append(f"{path.relative_to(tests)}:{node.lineno}:{node.name}")
    assert not empty, "Tests without executable checks: " + ", ".join(sorted(empty))
