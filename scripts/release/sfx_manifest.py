#!/usr/bin/env python3
"""Build/verify the SFX binding to the canonical inner release ZIP."""
import argparse
import json
from pathlib import Path
import re
import stat
import zipfile

from release_package import file_digest, verify, MIGRATION_CLASS

SHA = re.compile(r"[0-9a-f]{40}")


def regular(path, limit):
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size > limit:
        raise ValueError("invalid stage member")


def expected(package, checksum, public_sha, backend_sha):
    regular(package, 512 * 1024 * 1024)
    regular(checksum, 256)
    if not SHA.fullmatch(public_sha) or not SHA.fullmatch(backend_sha):
        raise ValueError("invalid source pin")
    metadata, files = verify(package, checksum)
    result = {
        "schema": 1, "platform": "ubuntu-24.04-amd64-arm64",
        "version": metadata["version"], "release_sha": metadata["source_commit"],
        "public_sha": public_sha, "backend_sha": backend_sha,
        "zip_name": package.name, "zip_sha256": file_digest(package),
        "zip_bytes": package.stat().st_size,
        "update_policy": json.loads(files["UPDATE_POLICY.json"]),
    }
    if "series" in metadata:
        result["series"] = metadata["series"]
        if "legacy_predecessor" in metadata:
            result["legacy_predecessor"] = metadata["legacy_predecessor"]
    return result


def main():
    parser = argparse.ArgumentParser(description="Привязка SFX к каноническому ZIP")
    parser.add_argument("action", choices=("build", "verify"))
    parser.add_argument("package", type=Path)
    parser.add_argument("checksum", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--source-lock", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "build":
            if args.source_lock is None:
                raise ValueError("source lock required")
            regular(args.source_lock, 65536)
            source = json.loads(args.source_lock.read_bytes())
            data = expected(args.package, args.checksum, source["public_sha"], source["backend_projection_sha"])
            if "series" in data and source["provenance"]["release_semver_transition"]["official_series"] != data["series"]:
                raise ValueError("source lock series differs from signed package")
            with args.manifest.open("x", encoding="utf-8") as output:
                json.dump(data, output, sort_keys=True, indent=2)
                output.write("\n")
        else:
            regular(args.manifest, 65536)
            actual = json.loads(args.manifest.read_bytes())
            data = expected(args.package, args.checksum, actual["public_sha"], actual["backend_sha"])
            if actual != data or data["update_policy"] != {"database_migration_class": MIGRATION_CLASS}:
                raise ValueError("manifest mismatch")
        print("[EFHC] Манифест и канонический ZIP проверены: " + data["version"])
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        raise SystemExit("[EFHC] Манифест или внутренний ZIP не прошли проверку.") from None


if __name__ == "__main__":
    main()
