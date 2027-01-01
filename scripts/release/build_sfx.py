#!/usr/bin/env python3
"""Prepare a non-numbered SFX candidate from a pinned clean private release.

No Docker, deployment, production keys, GitHub publication or network actions.
Run from a trusted checkout; use only an independently installed Makeself.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time

from release_package import build, file_digest, verify
from sfx_manifest import expected
from sfx_verify import authenticate

MAKESELF_VERSION = "2.5.0"
PIN = re.compile(r"[0-9a-f]{40}")
STAGE_SCRIPTS = ("sfx_setup.sh", "release_package.py", "sfx_manifest.py")


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def inventory(directory):
    result = {}
    for path in directory.iterdir():
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("unexpected stage member")
        result[path.name] = file_digest(path)
    return result


def main():
    parser = argparse.ArgumentParser(description="Сборка неномерного тестового SFX EFHC")
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--makeself", default="makeself")
    args = parser.parse_args()
    started = time.monotonic()
    os.umask(0o077)
    root = Path(git("rev-parse", "--show-toplevel"))
    os.chdir(root)
    if not PIN.fullmatch(args.expected_sha) or git("rev-parse", "HEAD") != args.expected_sha:
        raise ValueError("checkout pin mismatch")
    if git("status", "--porcelain", "--untracked-files=all"):
        raise ValueError("checkout must be clean")
    origin = git("remote", "get-url", "origin")
    if not re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)EFHC-Project/EFHC(?:\.git)?", origin, re.I):
        raise ValueError("clean release origin required")
    source = json.loads(git("show", "HEAD:RELEASE_SOURCE.json"))
    if (source.get("public_repo") != "gly-efhc/efhc"
            or source.get("backend_projection_repo") != "EFHC-Project/EFHC_cod"
            or source.get("backend_parity") != "EXACT_EXCEPT_EXCLUDED_TEST_FILES"
            or not PIN.fullmatch(source["public_sha"])
            or not PIN.fullmatch(source["backend_projection_sha"])):
        raise ValueError("source lock invalid")
    makeself = shutil.which(args.makeself)
    if not makeself or subprocess.check_output([makeself, "--version"], text=True).strip() != "Makeself version " + MAKESELF_VERSION:
        raise ValueError("trusted Makeself 2.5.0 required")
    if args.output.is_symlink():
        raise ValueError("output symlink is not allowed")
    output = args.output.resolve()
    if output == root or root in output.parents or output.exists():
        raise ValueError("new output directory outside checkout required")
    if not output.parent.is_dir():
        raise ValueError("output parent must already exist")
    with tempfile.TemporaryDirectory(prefix=".efhc-sfx-", dir=output.parent) as name:
        work = Path(name)
        stage, deliver, home = (work / n for n in ("stage", "deliver", "gnupg"))
        for directory in (stage, deliver, home):
            directory.mkdir(mode=0o700)
        build(stage)
        packages = list(stage.glob("EFHC_Bot_v*.zip"))
        if len(packages) != 1:
            raise ValueError("expected one ZIP")
        package = packages[0]
        checksum = package.with_suffix(".zip.sha256")
        metadata, files = verify(package, checksum)
        if metadata["source_commit"] != args.expected_sha or files[".env.example"] != (root / ".env.example").read_bytes():
            raise ValueError("embedded source or ENV mismatch")
        manifest = expected(package, checksum, source["public_sha"], source["backend_projection_sha"])
        if "series" in manifest and source["provenance"]["release_semver_transition"]["official_series"] != manifest["series"]:
            raise ValueError("source lock series differs from signed package")
        (stage / "SFX_MANIFEST.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
        for filename in STAGE_SCRIPTS:
            target = stage / filename
            target.write_bytes(files["scripts/release/" + filename])
            target.chmod(0o700 if filename.endswith(".sh") else 0o600)
        (stage / "README.txt").write_text("EFHC test candidate. Verify outer SHA-256 and GPG fingerprint with an independent trusted key before execution. --inspect is read-only; --apply is explicit. No official release.\n")
        inventory_before = inventory(stage)
        if set(inventory_before) != {package.name, checksum.name, "SFX_MANIFEST.json", "README.txt", *STAGE_SCRIPTS}:
            raise ValueError("unexpected payload")
        artifact = deliver / f"efhc-sfx-candidate-{args.expected_sha}.run"
        run(makeself, "--nocomp", "--sha256", "--nochown", "--nox11", "--noprogress",
            str(stage), str(artifact), "EFHC test candidate", "./sfx_setup.sh")
        artifact.chmod(0o700)
        sidecar = deliver / (artifact.name + ".sha256")
        sidecar.write_text(f"{file_digest(artifact)}  {artifact.name}\n")
        signature = deliver / (artifact.name + ".sig")
        keyring = deliver / "TEST-trusted.gpg"
        # Deliberately ephemeral test identity; never accepts a production key.
        gpg = ("gpg", "--homedir", str(home), "--batch", "--pinentry-mode", "loopback", "--passphrase", "")
        run(*gpg, "--quick-generate-key", "EFHC disposable SFX fixture <fixture@example.invalid>", "ed25519", "sign", "7d")
        lines = subprocess.check_output([*gpg, "--with-colons", "--list-keys"], text=True).splitlines()
        fingerprint = next(line.split(":")[9] for line in lines if line.startswith("fpr:"))
        run(*gpg, "--local-user", fingerprint, "--detach-sign", "--output", str(signature), str(artifact))
        with keyring.open("xb") as out:
            run(*gpg, "--export", fingerprint, stdout=out)
        authenticated = work / "authenticated"
        authenticated.mkdir(mode=0o700)
        trusted = authenticate(authenticated, artifact, sidecar, signature, keyring, fingerprint)
        run("bash", str(trusted), "--check")
        extracted = work / "extracted"
        run("bash", str(trusted), "--noexec", "--target", str(extracted))
        if inventory(extracted) != inventory_before:
            raise ValueError("extracted payload differs")
        run("bash", str(trusted), "--", "--inspect")
        shutil.copyfile(stage / "SFX_MANIFEST.json", deliver / "SFX_MANIFEST.json")
        shutil.copyfile(package, deliver / package.name)
        shutil.copyfile(checksum, deliver / checksum.name)
        (deliver / "TEST-fingerprint.txt").write_text(fingerprint + "\n")
        (deliver / "sfx_verify.py").write_bytes(files["scripts/release/sfx_verify.py"])
        evidence = {
            "status": "PACKAGING_VERIFIED_TEST_ONLY", "release_sha": args.expected_sha,
            "public_sha": source["public_sha"], "backend_sha": source["backend_projection_sha"],
            "makeself_version": MAKESELF_VERSION, "sfx_bytes": artifact.stat().st_size,
            "sfx_sha256": file_digest(artifact), "zip_bytes": package.stat().st_size,
            "zip_sha256": file_digest(package), "test_fingerprint": fingerprint,
            "payload_inventory": inventory_before, "elapsed_seconds": round(time.monotonic() - started, 3),
            "runtime_e2e": "NOT_RUN", "official_series": "UNNUMBERED_TEST",
        }
        (deliver / "PACKAGING_EVIDENCE.json").write_text(json.dumps(evidence, sort_keys=True, indent=2) + "\n")
        os.rename(deliver, output)
        print(json.dumps(evidence, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, StopIteration, subprocess.SubprocessError):
        raise SystemExit("[EFHC] Сборка не прошла проверку. Не публикуйте непроверенный кандидат.") from None
