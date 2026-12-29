"""One-shot, read-only public dependency resolution. Proposal files only."""
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version, InvalidVersion

ROOT = Path.cwd()
OUT = Path(os.environ["RUNNER_TEMP"]) / "efhc-dependency-proposal"
OUT.mkdir(parents=True, exist_ok=True)
report = {"source": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(), "npm": {}, "pypi": {}}

def run(args, cwd=None, timeout=180, env=None):
    proc = subprocess.run(args, cwd=cwd, text=True, capture_output=True, timeout=timeout, env=env)
    return {"status": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}

def get_json(url):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "EFHC-dependency-resolution"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)

def npm_meta(name, tag="latest"):
    proc = run(["npm", "view", f"{name}@{tag}", "version", "engines", "peerDependencies", "dependencies", "dist.integrity", "--json"], ROOT / "frontend", 45)
    if proc["status"] != 0:
        raise RuntimeError(f"npm registry read failed for {name}: {proc['stderr'][:600]}")
    meta = json.loads(proc["stdout"])
    if isinstance(meta, list):
        meta = max((x for x in meta if re.fullmatch(r"\d+\.\d+\.\d+", x["version"])), key=lambda x: tuple(map(int, x["version"].split("."))))
    if not re.fullmatch(r"\d+\.\d+\.\d+", meta["version"]):
        raise RuntimeError(f"nonstable npm target for {name}")
    return meta

def resolve_npm():
    dest = Path(tempfile.mkdtemp(prefix="efhc-npm-proposal-"))
    shutil.copy2(ROOT / "frontend/package.json", dest / "package.json")
    shutil.copy2(ROOT / "frontend/package-lock.json", dest / "package-lock.json")
    package = json.loads((dest / "package.json").read_text())
    old_lock = json.loads((dest / "package-lock.json").read_text())
    targets = {}
    for group in ("dependencies", "devDependencies", "optionalDependencies"):
        for name, spec in package.get(group, {}).items():
            latest = npm_meta(name)
            # Types must describe the runtime actually supported by this project.
            selected = npm_meta(name, "24") if name == "@types/node" and int(latest["version"].split(".")[0]) != 24 else latest
            if name == "typescript" and int(latest["version"].split(".")[0]) >= 7:
                # Native CI demonstrated the 7.x Go compiler lacks the JS API
                # used by existing production-adjacent transpilation contracts.
                selected = npm_meta(name, "6")
            old = old_lock.get("packages", {}).get("node_modules/" + name, {}).get("version")
            if old and Version(selected["version"]) < Version(old):
                raise RuntimeError(f"refuse npm downgrade: {name} {old} -> {selected['version']}")
            targets[name] = {"declared": spec, "locked": old, "latest": latest["version"], "target": selected["version"],
                             "engines": selected.get("engines", {}), "peerDependencies": selected.get("peerDependencies", {}),
                             "dependencies": selected.get("dependencies", {}), "integrity": selected.get("dist.integrity"),
                             "note": ("runtime Node 24 types" if name == "@types/node" else "latest JS compiler API line; TS7 native CI incompatible") if selected != latest else ""}
            package[group][name] = selected["version"]
    (dest / "package.json").write_text(json.dumps(package, indent=2, ensure_ascii=False) + "\n")
    out = OUT / "frontend"
    out.mkdir()
    shutil.copy2(dest / "package.json", out / "package.json")
    report["npm"] = {"node": run(["node", "--version"])["stdout"].strip(), "targets": targets}
    result = run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--strict-peer-deps", "--engine-strict", "--no-audit", "--no-fund"], dest, 480)
    report["npm"]["resolve"] = {"status": result["status"], "stdout": result["stdout"][-3000:], "stderr": result["stderr"][-10000:]}
    if result["status"] == 0:
        shutil.copy2(dest / "package-lock.json", out / "package-lock.json")
        lock = json.loads((out / "package-lock.json").read_text())
        report["npm"]["resolved_count"] = len(lock.get("packages", {}))
        report["npm"]["sdk_copies"] = sum(k.endswith("node_modules/@tonconnect/sdk") for k in lock["packages"])
        report["npm"]["floors"] = {k: v["target"] for k, v in targets.items()}
    report["npm"]["resolved"] = result["status"] == 0

def stable_pypi(name):
    data = get_json("https://pypi.org/pypi/" + name + "/json")
    versions = []
    for raw, files in data.get("releases", {}).items():
        try:
            version = Version(raw)
        except InvalidVersion:
            continue
        if version.is_prerelease or version.is_devrelease or not files:
            continue
        valid = []
        for file in files:
            if file.get("yanked"):
                continue
            try:
                spec = SpecifierSet(file.get("requires_python") or "")
                if all(spec.contains(v) for v in ("3.11.0", "3.12.0")):
                    valid.append(file)
            except Exception:
                continue
        if valid:
            versions.append(version)
    if not versions:
        raise RuntimeError(f"no stable Python 3.11/3.12 compatible PyPI release for {name}")
    target = str(max(versions))
    exact = get_json("https://pypi.org/pypi/" + name + "/" + target + "/json")["info"]
    return {"latest": data["info"]["version"], "target": target, "requires_python": exact.get("requires_python"),
            "requires_dist": exact.get("requires_dist") or []}

def resolve_python():
    files = ["backend/requirements.txt", "requirements-dev.txt", "requirements-test.txt"]
    out = OUT / "python"
    out.mkdir()
    resolved_names = {}
    old = {}
    for line in (ROOT / "backend/requirements.lock").read_text().splitlines():
        if "==" in line and not line.startswith((" ", "#")):
            name, version = line.split("==", 1)
            old[re.sub(r"[-_.]+", "-", name).lower()] = version.split(";", 1)[0].strip()
    for filename in files:
        new_lines = []
        for line in (ROOT / filename).read_text().splitlines():
            if not line.strip() or line.lstrip().startswith(("#", "-r")):
                new_lines.append(line)
                continue
            req = Requirement(line)
            normal = re.sub(r"[-_.]+", "-", req.name).lower()
            if normal not in resolved_names:
                meta = stable_pypi(req.name)
                target = meta["target"]
                if normal in old and Version(target) < Version(old[normal]):
                    raise RuntimeError(f"refuse Python downgrade {normal}: {old[normal]} -> {target}")
                resolved_names[normal] = {**meta, "locked": old.get(normal)}
            target = resolved_names[normal]["target"]
            extras = "[" + ",".join(sorted(req.extras)) + "]" if req.extras else ""
            marker = "; " + str(req.marker) if req.marker else ""
            # Test pins reproduce the actual test environment; the separate floor accepts later updates.
            operator = "==" if filename == "requirements-test.txt" else ">="
            new_lines.append(f"{req.name}{extras}{operator}{target}{marker}")
        target_path = out / filename
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text("\n".join(new_lines) + "\n")
    report["pypi"] = {"targets": resolved_names, "python": ["3.11", "3.12"]}
    runtime = run(["uv", "pip", "compile", "backend/requirements.txt", "--python-version", "3.11", "--upgrade", "-o", "backend/requirements.lock"], out, 480)
    report["pypi"]["runtime"] = {"status": runtime["status"], "stdout": runtime["stdout"][-3000:], "stderr": runtime["stderr"][-10000:]}
    combined = run(["uv", "pip", "compile", "backend/requirements.txt", "requirements-dev.txt", "requirements-test.txt", "--python-version", "3.11", "--upgrade", "-o", "qualification-only.lock"], out, 480)
    report["pypi"]["combined"] = {"status": combined["status"], "stdout": combined["stdout"][-3000:], "stderr": combined["stderr"][-10000:]}
    report["pypi"]["resolved"] = runtime["status"] == 0 and combined["status"] == 0
    report["pypi"]["floors"] = {name: v["target"] for name, v in resolved_names.items()}

for name, fn in [("npm", resolve_npm)]:
    try:
        fn()
    except Exception as exc:
        report.setdefault(name, {})["resolver_exception"] = f"{type(exc).__name__}: {str(exc)[:1000]}"
        report[name]["resolved"] = False

(OUT / "resolution-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
print("EFHC_RESOLVER_STATUS " + json.dumps({"source": report["source"], "npm": report["npm"].get("resolved"), "pypi": report["pypi"].get("resolved")}))
# Output only public proposal artifacts (no secrets or environment values), in bounded lossless chunks.
import hashlib
for path in sorted(OUT.rglob("*")):
    if not path.is_file():
        continue
    name = str(path.relative_to(OUT))
    data = path.read_bytes()
    enc = base64.b64encode(data).decode()
    print("EFHC_RESOLVER_FILE " + json.dumps({"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "chunks": (len(enc) + 1599) // 1600}))
    for index, off in enumerate(range(0, len(enc), 1600)):
        print("EFHC_RESOLVER_CHUNK " + json.dumps({"path": name, "i": index, "data": enc[off: off+1600]}))
