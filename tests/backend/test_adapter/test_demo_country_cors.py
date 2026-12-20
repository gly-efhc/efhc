"""The TEST wrapper must not hide the country hint from browser JavaScript."""
import ast
from pathlib import Path


def test_demo_cors_exposes_country_hint():
    root = Path(__file__).resolve().parents[3]
    source = root / "environments" / "test" / "demo_backend" / "asgi.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    cors = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_middleware"
        and node.args
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == "CORSMiddleware"
    )
    exposed = next(entry.value for entry in cors.keywords if entry.arg == "expose_headers")
    assert "X-EFHC-Country-Hint" in ast.literal_eval(exposed)
