#!/usr/bin/env python3
"""Build and verify the portable release package using checked-in assets."""

import argparse
import hashlib
import io
import os
import json
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tarfile
import zipfile


REQUIRED = {
    ".dockerignore", ".env.example", "Caddyfile", "Dockerfile.backend",
    "Dockerfile.frontend", "VERSION", "docker-compose.yml",
    "backend/migrations/env.py", "backend/requirements.lock",
    "frontend/package-lock.json", "frontend/release-assets-manifest.json",
    "scripts/release/deploy.sh", "scripts/release/update.sh",
    "scripts/release/backup_postgres.sh", "scripts/release/restore_postgres.sh",
    "scripts/release/install_release.sh", "scripts/release/rollback_release.sh",
}
SOURCE_PATHS = [
    ".dockerignore", ".env.example", "Caddyfile", "Dockerfile.backend",
    "Dockerfile.frontend", "VERSION", "docker-compose.yml", "LICENSE.txt",
    "backend", "frontend", "contracts", "scripts/release",
]
METADATA = {"RELEASE_METADATA.json", "UPDATE_POLICY.json", "release-manifest.json", "SHA256SUMS"}
SHA256 = re.compile(r"[0-9a-f]{64}")
VERSION = re.compile(r"[0-9]{1,6}\.[0-9]{1,6}")
MIGRATION_CLASS = "ADDITIVE_APPROVED_TABLES"
LEGACY_MIGRATION_CLASS = "NO_DATABASE_CHANGE"
MIGRATION_CLASSES = {MIGRATION_CLASS, LEGACY_MIGRATION_CLASS}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def approved_path(name):
    parts = PurePosixPath(name).parts
    return (
        parts and "/".join(parts) == name and ".." not in parts
        and not name.startswith("/") and "\\" not in name
        and all(
            re.fullmatch(r"[\w.()+@ -]+", part, re.ASCII)
            or (
                name == "frontend/src/pages/invitation/[locale].tsx"
                and part == "[locale].tsx"
            )
            for part in parts
        )
        and not {"node_modules", ".next", ".git", "secrets", "backups"}.intersection(parts)
        and (name == ".env.example" or all(not part.startswith(".env") for part in parts))
        and not name.endswith((".pem", ".key", ".sql", ".dump"))
        and any(name == path or name.startswith(path + "/") for path in SOURCE_PATHS + sorted(METADATA))
    )


def sums(files):
    return "".join(f"{digest(data)}  {name}\n" for name, data in sorted(files.items())).encode()


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def package_name(version):
    return f"EFHC_Bot_v{version.replace('.', '_')}.zip"


def build(destination):
    archive = subprocess.check_output(["git", "archive", "HEAD", "--", *SOURCE_PATHS])
    source_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    files, executable = {}, set()
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        for entry in source:
            if entry.isdir():
                continue
            if entry.name == "frontend/.env.demo.example":
                continue
            if not entry.isfile() or not approved_path(entry.name):
                raise ValueError("unexpected release source path or file type")
            files[entry.name] = source.extractfile(entry).read()
            if entry.mode & stat.S_IXUSR:
                executable.add(entry.name)
    if not REQUIRED <= files.keys():
        raise ValueError("production sources are incomplete")
    version = files["VERSION"].decode().strip()
    if not VERSION.fullmatch(version):
        raise ValueError("invalid VERSION")
    files["RELEASE_METADATA.json"] = json_bytes({"source_commit": source_commit, "version": version})
    files["UPDATE_POLICY.json"] = json_bytes({"database_migration_class": MIGRATION_CLASS})
    files["release-manifest.json"] = json_bytes({"files": sorted(files)})
    files["SHA256SUMS"] = sums(files)
    path = destination / package_name(version)
    sidecar = path.with_suffix(".zip.sha256")
    if sidecar.exists():
        raise ValueError("release checksum already exists")
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as output:
        for name, data in sorted(files.items()):
            item = zipfile.ZipInfo(name)
            item.create_system = 3
            item.external_attr = (stat.S_IFREG | (0o755 if name in executable else 0o644)) << 16
            output.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED)
    with sidecar.open("x") as stream:
        stream.write(f"{file_digest(path)}  {path.name}\n")
    print(path)


def verify(path, sidecar, extract=None):
    size_limit = 512 * 1024 * 1024
    if path.stat().st_size > size_limit or sidecar.stat().st_size > 256:
        raise ValueError("release package exceeds size limit")
    expected = f"{file_digest(path)}  {path.name}\n"
    if sidecar.read_text() != expected:
        raise ValueError("release ZIP checksum mismatch")
    with zipfile.ZipFile(path) as source:
        members = source.infolist()
        names = set()
        if len(members) > 10000 or sum(item.file_size for item in members) > size_limit:
            raise ValueError("unpacked release exceeds size limit")
        for item in members:
            if (item.filename in names or not approved_path(item.filename)
                    or not stat.S_ISREG(item.external_attr >> 16) or item.orig_filename != item.filename):
                raise ValueError("invalid release ZIP member")
            names.add(item.filename)
        if not REQUIRED | METADATA <= names:
            raise ValueError("release package is incomplete")
        files = {item.filename: source.read(item) for item in members}
        checksum_data = files.pop("SHA256SUMS")
        if checksum_data != sums(files):
            raise ValueError("internal release checksum mismatch")
        manifest = json.loads(files["release-manifest.json"])
        if manifest != {"files": sorted(names - {"SHA256SUMS", "release-manifest.json"})}:
            raise ValueError("release file inventory mismatch")
        metadata = json.loads(files["RELEASE_METADATA.json"])
        identity = metadata["source_commit"]
        version = metadata["version"]
        if (not re.fullmatch(r"[0-9a-f]{40}", identity) or not VERSION.fullmatch(version)
                or files["VERSION"].decode().strip() != version or path.name != package_name(version)):
            raise ValueError("release version or source mismatch")
        policy = json.loads(files["UPDATE_POLICY.json"])
        if (not isinstance(policy, dict)
                or set(policy) != {"database_migration_class"}
                or policy["database_migration_class"] not in MIGRATION_CLASSES):
            raise ValueError("database migration class is unsupported")
        if policy["database_migration_class"] == MIGRATION_CLASS and not {
            "backend/app/release/database_additive_upgrade.py",
            "scripts/release/credential_env.py",
        } <= names:
            raise ValueError("signed additive upgrade sources missing")
        if extract is not None:
            extract_verified(extract, members, files | {"SHA256SUMS": checksum_data})
    return metadata, files


def extract_verified(destination, members, files):
    destination.mkdir(mode=0o700)
    for item in members:
        target = destination / item.filename
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(files[item.filename])
        target.chmod(0o700 if item.external_attr >> 16 & stat.S_IXUSR else 0o600)


def verify_update(current, target, checksum, directory):
    metadata, files = verify(target, checksum, extract=directory)
    installed = (current / "VERSION").read_text().strip()
    if not VERSION.fullmatch(installed):
        raise ValueError("invalid active release version")
    before = tuple(map(int, installed.split(".")))
    after = tuple(map(int, metadata["version"].split(".")))
    if after != (before[0], before[1] + 1):
        raise ValueError("target must be the next sequential release")
    prefix = "backend/migrations/"
    old = {path.relative_to(current).as_posix(): path.read_bytes()
           for path in (current / prefix).rglob("*") if path.is_file() and "__pycache__" not in path.parts}
    new = {name: data for name, data in files.items() if name.startswith(prefix)}
    if old != new:
        raise ValueError("migration files changed under NO_DATABASE_CHANGE")
    if (current / "docker-compose.yml").read_bytes() != files["docker-compose.yml"]:
        raise ValueError("Compose topology changed under NO_DATABASE_CHANGE")
    return metadata


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("build", "verify", "update", "policy"))
    parser.add_argument("path", type=Path)
    parser.add_argument("checksum", type=Path, nargs="?")
    parser.add_argument("--extract", type=Path)
    parser.add_argument("--current", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "build":
            build(args.path)
        elif args.action == "policy":
            _, files = verify(args.path, args.checksum)
            print(json.loads(files["UPDATE_POLICY.json"])["database_migration_class"])
        elif args.action == "update":
            print(verify_update(args.current, args.path, args.checksum, args.extract)["source_commit"])
        else:
            print(verify(args.path, args.checksum, args.extract)[0]["source_commit"])
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        raise SystemExit(f"[EFHC] {exc}") from None


if __name__ == "__main__":
    os.umask(0o077)
    main()
