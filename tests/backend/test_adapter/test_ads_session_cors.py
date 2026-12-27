"""The browser must be able to preflight the exact two ad context headers."""
import ast
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient


def test_ads_session_exact_preflight():
    root = Path(__file__).resolve().parents[3]
    paths = ("backend/app/main.py", "environments/test/demo_backend/asgi.py")
    origin = "https://gly-efhc.github.io"
    for path in paths:
        tree = ast.parse((root / path).read_text(encoding="utf-8"))
        cors = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_middleware"
            and node.args
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id == "CORSMiddleware"
        )
        headers = ast.literal_eval(next(item.value for item in cors.keywords if item.arg == "allow_headers"))
        methods = ast.literal_eval(next(item.value for item in cors.keywords if item.arg == "allow_methods"))
        assert "*" not in headers
        app = FastAPI()
        app.add_middleware(CORSMiddleware, allow_origins=[origin], allow_headers=headers,
                           allow_methods=methods, allow_credentials=True)
        client = TestClient(app)
        preflight = {"Origin": origin, "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "authorization,content-type,x-app-language,x-efhc-platform"}
        assert client.options("/api/ads/session", headers=preflight).status_code == 200, path
        assert client.options("/api/ads/session", headers={**preflight, "Origin": "https://untrusted.invalid"}).status_code == 400
        assert client.options("/api/ads/session", headers={**preflight, "Access-Control-Request-Headers": "x-unapproved"}).status_code == 400
