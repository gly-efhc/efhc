"""Read-only diagnostic: real FastAPI schema/DI snapshot, never starts lifespan."""
from __future__ import annotations
import argparse
import dataclasses
import hashlib
import importlib
import importlib.metadata
import json
import os
import platform
import re
import sys
import typing
from pathlib import Path

HTTP = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}

def callable_name(obj):
    return (
        getattr(obj, "__module__", type(obj).__module__),
        getattr(obj, "__qualname__", type(obj).__qualname__),
    )

def norm(obj):
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, dict):
        return {str(k): norm(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [norm(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted((norm(v) for v in obj), key=lambda v: json.dumps(v, sort_keys=True))
    origin = typing.get_origin(obj)
    if origin is not None:
        return {"origin": norm(origin), "args": norm(typing.get_args(obj))}
    if isinstance(obj, type) or callable(obj):
        return {"callable": list(callable_name(obj))}
    if dataclasses.is_dataclass(obj):
        return {"class": list(callable_name(type(obj))),
                "fields": {f.name: norm(getattr(obj, f.name))
                           for f in dataclasses.fields(obj)}}
    rep = repr(obj)
    if re.search(r"\bat 0x[0-9a-fA-F]+", rep):
        raise RuntimeError("Noncanonical field metadata type " + str(type(obj)))
    return {"class": list(callable_name(type(obj))), "value": rep}

def snapshot(app):
    schema = app.openapi()
    ids = {}
    def identifier(call):
        if call is None:
            return None
        # Relative alias groups preserve same callable reuse across graph.
        # Object addresses are not emitted.
        ident = id(call)
        if ident not in ids:
            ids[ident] = len(ids) + 1
        return {"name": list(callable_name(call)), "identity": ids[ident]}

    def field(f):
        info = f.field_info
        if not hasattr(info, "asdict"):
            raise RuntimeError("Unsupported Pydantic FieldInfo version")
        return {"name": f.name, "alias": f.alias,
                "kind": list(callable_name(type(info))),
                "info": norm(info.asdict())}

    def depender(d):
        keys = ("name", "use_cache", "scope", "path",
                "request_param_name", "websocket_param_name",
                "http_connection_param_name", "response_param_name",
                "background_tasks_param_name", "security_scopes_param_name",
                "own_oauth_scopes", "parent_oauth_scopes", "security_scopes")
        result = {k: norm(getattr(d, k, None)) for k in keys}
        result["call"] = identifier(d.call)
        for k in ("path_params", "query_params", "header_params",
                  "cookie_params", "body_params"):
            result[k] = [field(f) for f in getattr(d, k, [])]
        result["dependencies"] = [depender(child) for child in d.dependencies]
        return result

    # FastAPI versions may represent included routers lazily.
    def effective(routes):
        for route in routes:
            if hasattr(route, "effective_route_contexts"):
                yield from route.effective_route_contexts()
            else:
                yield route

    rows = []
    for route in effective(app.routes):
        d = getattr(route, "dependant", None)
        methods = getattr(route, "methods", None)
        if d is None or not methods:
            continue
        rows.append({
            "path": route.path,
            "methods": sorted(methods),
            "name": route.name,
            "include_in_schema": route.include_in_schema,
            "status_code": route.status_code,
            "strict_content_type": getattr(route, "strict_content_type", None),
            "embed_body_fields": getattr(route, "_embed_body_fields", None),
            "graph": depender(d),
        })
    ops = {(path, method.upper()) for path, methods in schema["paths"].items()
           for method in methods if method in HTTP}
    covered = {(row["path"], method) for row in rows
               if row["include_in_schema"] for method in row["methods"]}
    if not rows or not ops or ops - covered:
        raise RuntimeError(f"Incomplete DI coverage: {sorted(ops-covered)}")
    return {
        "versions": {"python": platform.python_version(), **{
            name: importlib.metadata.version(name)
            for name in ("fastapi", "pydantic", "starlette")}},
        "openapi": schema,
        "routes": rows,
        "overrides": [{"source": identifier(src), "target": identifier(dst)}
                      for src, dst in app.dependency_overrides.items()],
    }

def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode()

def differences(a, b, path="$", limit=30):
    if a == b:
        return []
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in sorted(a.keys() | b.keys()):
            if key not in a or key not in b:
                out.append(f"{path}.{key}: presence")
            else:
                out += differences(a[key], b[key], f"{path}.{key}", limit)
            if len(out) >= limit:
                break
        return out[:limit]
    if isinstance(a, list) and isinstance(b, list):
        out = []
        if len(a) != len(b):
            out.append(f"{path}: length")
        for i, (av, bv) in enumerate(zip(a,b)):
            out += differences(av,bv,f"{path}[{i}]",limit)
            if len(out) >= limit:
                break
        return out[:limit]
    return [path + ": value"]

def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("--root", type=Path, required=True)
    s.add_argument("--entry", default="app.main:app")
    s.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("compare")
    c.add_argument("baseline", type=Path)
    c.add_argument("candidate", type=Path)
    args = ap.parse_args()
    if args.command == "snapshot":
        if os.environ.get("ALLOW_REAL_FUNDS", "").lower() not in {"0", "false", "no"}:
            raise RuntimeError("Explicit ALLOW_REAL_FUNDS=false required")
        if os.environ.get("ENV","").lower() in {"prod","production","stage","staging"}:
            raise RuntimeError("No production/stage diagnostic")
        if os.environ.get("TON_NETWORK","mainnet") != "mainnet":
            raise RuntimeError("Canonical Mainnet configuration required")
        os.environ["RUN_EMBEDDED_TON_AGENT"]="false"
        os.environ["ALLOW_INSECURE_USER_HEADERS"]="false"
        os.environ.setdefault("ENV","local")
        os.environ.setdefault("SERVERLESS","true")
        sys.path[:0] = [str(args.root.resolve()/"backend"),
                        str(args.root.resolve()/"environments/test")]
        module, name = args.entry.split(":")
        app = getattr(importlib.import_module(module), name)
        data = snapshot(app)
        if args.entry == "demo_backend.asgi:app":
            from unittest.mock import patch
            from demo_backend.config import DemoConfig
            from demo_backend.routes import DemoRoutes
            from demo_backend.session_store import DemoSessionStore
            async def fixture_db():
                yield object()
            with patch.object(DemoRoutes, "_dependency", return_value=fixture_db):
                controller = DemoRoutes(DemoConfig.from_env(), DemoSessionStore())
                bindings = [
                    dep.call
                    for route in controller.router.routes
                    if getattr(route, "dependant", None) is not None
                    for dep in route.dependant.dependencies
                    if dep.name == "db"
                ]
                assert len(bindings) == 10 and all(fn is fixture_db for fn in bindings), (
                    "Per-controller dependency factory not preserved", len(bindings)
                )
                data["isolated_factory_db_bindings"] = len(bindings)
                print("INJECTED_DB_FACTORY_BINDINGS", len(bindings))
        raw = canonical(data)
        args.out.write_bytes(raw)
        print(json.dumps({"sha256":hashlib.sha256(raw).hexdigest(),
                          "route_rows":len(data["routes"]),
                          "openapi_paths":len(data["openapi"]["paths"]),
                          "runtime":data["versions"]}))
    else:
        a, b = (json.loads(p.read_bytes()) for p in (args.baseline,args.candidate))
        diff = differences(a,b)
        print(json.dumps({"status":"PASS" if not diff else "DIFF",
                          "baseline_sha256":hashlib.sha256(canonical(a)).hexdigest(),
                          "candidate_sha256":hashlib.sha256(canonical(b)).hexdigest(),
                          "difference_paths":diff}))
        return 1 if diff else 0

if __name__ == "__main__":
    raise SystemExit(main())
