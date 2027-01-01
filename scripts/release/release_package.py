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
LEGACY_VERSION = re.compile(r"[0-9]{1,6}\.[0-9]{1,6}")
SEMVER_VERSION = re.compile(
    r"(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\."
    r"(?:0|[1-9][0-9]{0,5})"
)
VERSION = re.compile(f"(?:{LEGACY_VERSION.pattern}|{SEMVER_VERSION.pattern})")
SERIES = re.compile(r"0[0-9]{3}")
SERIES_MARKER = "backend/EFHC_PACKAGE_SERIES"
SOURCE_MARKER = "backend/EFHC_PACKAGE_SOURCE"
PREDECESSOR = "scripts/release/series_predecessor.json"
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


def valid_series(value):
    return isinstance(value, str) and value != "0000" and SERIES.fullmatch(value)


def release_id(metadata):
    version = metadata["version"]
    series = metadata.get("series")
    if not VERSION.fullmatch(version):
        raise ValueError("invalid release version")
    if series is None:
        return version
    if not SEMVER_VERSION.fullmatch(version) or not valid_series(series):
        raise ValueError("invalid release series")
    return f"{version}.{series}"


def package_name(version, series=None):
    identity = release_id({"version": version, "series": series})
    return f"EFHC_Bot_v{identity.replace('.', '_')}.zip"


def predecessor_data(files):
    if PREDECESSOR not in files:
        return None
    value = json.loads(files[PREDECESSOR])
    if (not isinstance(value, dict) or set(value) != {
        "version", "series", "source_commit", "zip_sha256", "manifest_sha256",
        "signer_fingerprint",
    } or not SEMVER_VERSION.fullmatch(value["version"])
        or not valid_series(value["series"])
        or not re.fullmatch(r"[0-9a-f]{40}", value["source_commit"])
        or not SHA256.fullmatch(value["zip_sha256"])
        or not SHA256.fullmatch(value["manifest_sha256"])
        or not re.fullmatch(r"[0-9A-F]{40}", value["signer_fingerprint"])):
        raise ValueError("invalid signed predecessor attestation")
    return value


def package_metadata(files, source_commit, version):
    result = {"source_commit": source_commit, "version": version}
    if SERIES_MARKER in files:
        raw = files[SERIES_MARKER]
        series = raw.decode("ascii").strip()
        if raw != (series + "\n").encode("ascii") or not valid_series(series):
            raise ValueError("invalid baked series marker")
        if files.get(SOURCE_MARKER) != (source_commit + "\n").encode("ascii"):
            raise ValueError("baked source identity mismatch")
        result["series"] = series
        predecessor = predecessor_data(files)
        if predecessor is not None:
            if int(predecessor["series"]) >= int(series):
                raise ValueError("nonmonotonic signed predecessor")
            result["legacy_predecessor"] = predecessor
    elif PREDECESSOR in files or SOURCE_MARKER in files:
        raise ValueError("predecessor requires signed series marker")
    release_id(result)
    return result


def is_next_version(installed, target):
    if SEMVER_VERSION.fullmatch(installed) and SEMVER_VERSION.fullmatch(target):
        a, b, c = map(int, installed.split("."))
        return tuple(map(int, target.split("."))) in {
            (a, b, c + 1), (a, b + 1, 0), (a + 1, 0, 0),
        }
    if LEGACY_VERSION.fullmatch(installed) and LEGACY_VERSION.fullmatch(target):
        a, b = map(int, installed.split("."))
        return tuple(map(int, target.split("."))) == (a, b + 1)
    return False


def installed_metadata(current):
    metadata = json.loads((current / "RELEASE_METADATA.json").read_bytes())
    version = (current / "VERSION").read_text().strip()
    if metadata["version"] != version:
        raise ValueError("active version mismatch")
    if "series" in metadata:
        raw = (current / SERIES_MARKER).read_bytes()
        if (raw != (metadata["series"] + "\n").encode("ascii")
            or (current / SOURCE_MARKER).read_bytes() != (metadata["source_commit"] + "\n").encode("ascii")):
            raise ValueError("active series mismatch")
    elif (current / SERIES_MARKER).exists():
        raise ValueError("unattested active series")
    release_id(metadata)
    return metadata


def verify_series_transition(installed, target, previous_package, previous_checksum):
    old_version, new_version = installed["version"], target["version"]
    old_series, new_series = installed.get("series"), target.get("series")
    if not new_series:
        if old_series or not is_next_version(old_version, new_version):
            raise ValueError("target must be the next sequential release")
        return
    if not previous_package or not previous_checksum:
        raise ValueError("verified retained predecessor package required")
    verified, _ = verify(previous_package, previous_checksum)
    if verified != installed:
        raise ValueError("active metadata differs from retained package")
    if old_series is None:
        predecessor = target.get("legacy_predecessor")
        if (not predecessor or predecessor["version"] != old_version
            or predecessor["source_commit"] != installed["source_commit"]
            or predecessor["zip_sha256"] != file_digest(previous_package)):
            raise ValueError("legacy predecessor is not attested by signed candidate")
        old_series = predecessor["series"]
    if int(new_series) <= int(old_series):
        raise ValueError("target series must strictly increase")
    if old_version != new_version and not is_next_version(old_version, new_version):
        raise ValueError("target semantic version is incompatible")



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
    if SERIES_MARKER in files:
        if SOURCE_MARKER in files:
            raise ValueError("source identity marker must be generated")
        files[SOURCE_MARKER] = (source_commit + "\n").encode("ascii")
    metadata = package_metadata(files, source_commit, version)
    files["RELEASE_METADATA.json"] = json_bytes(metadata)
    files["UPDATE_POLICY.json"] = json_bytes({"database_migration_class": MIGRATION_CLASS})
    files["release-manifest.json"] = json_bytes({"files": sorted(files)})
    files["SHA256SUMS"] = sums(files)
    path = destination / package_name(version, metadata.get("series"))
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
                or files["VERSION"].decode().strip() != version
                or metadata != package_metadata(files, identity, version)
                or path.name != package_name(version, metadata.get("series"))):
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


def verify_update(current, target, checksum, directory, previous_package=None, previous_checksum=None):
    metadata, files = verify(target, checksum, extract=directory)
    installed = (current / "VERSION").read_text().strip()
    if not VERSION.fullmatch(installed):
        raise ValueError("invalid active release version")
    if metadata.get("series") or (current / SERIES_MARKER).exists():
        verify_series_transition(installed_metadata(current), metadata, previous_package, previous_checksum)
    elif not is_next_version(installed, metadata["version"]):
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
    parser.add_argument("action", choices=("build", "verify", "update", "policy", "identity", "installed-identity"))
    parser.add_argument("path", type=Path)
    parser.add_argument("checksum", type=Path, nargs="?")
    parser.add_argument("--extract", type=Path)
    parser.add_argument("--current", type=Path)
    parser.add_argument("--previous-package", type=Path)
    parser.add_argument("--previous-checksum", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "build":
            build(args.path)
        elif args.action == "policy":
            _, files = verify(args.path, args.checksum)
            print(json.loads(files["UPDATE_POLICY.json"])["database_migration_class"])
        elif args.action == "update":
            print(verify_update(args.current, args.path, args.checksum, args.extract,
                                args.previous_package, args.previous_checksum)["source_commit"])
        elif args.action == "identity":
            print(release_id(verify(args.path, args.checksum)[0]))
        elif args.action == "installed-identity":
            print(release_id(installed_metadata(args.path)))
        else:
            print(verify(args.path, args.checksum, args.extract)[0]["source_commit"])
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        raise SystemExit(f"[EFHC] {exc}") from None


if __name__ == "__main__":
    os.umask(0o077)
    main()
