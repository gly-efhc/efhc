#!/usr/bin/env python3
"""Bounded DB-only import envelope and durable first-install state."""

import argparse
from datetime import datetime, timezone
import hashlib
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import tarfile

MEMBERS = ("postgres.dump", "metadata.json", "MANIFEST.sha256")
FORMAT = "EFHC_DB_BACKUP"
VERSION = (
    r"(?:0|[1-9][0-9]{0,5})\."
    r"(?:0|[1-9][0-9]{0,5})\."
    r"(?:0|[1-9][0-9]{0,5})"
)
BACKUP_ID = (
    r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-"
    r"[A-Za-z0-9]+\.tar\.gz\.enc"
)


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate metadata key")
        result[key] = value
    return result


class IncompatibleVersion(ValueError):
    pass


def verify_metadata(path, expected_version, database_major):
    if not re.fullmatch(VERSION, expected_version):
        raise ValueError("expected version must be signed SFX SemVer")
    data = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique_object,
    )
    expected_keys = {
        "format", "version", "database_major", "created_at",
        "source_backup_id",
    }
    if not isinstance(data, dict) or set(data) != expected_keys:
        raise ValueError("invalid database metadata")
    if (
        data["format"] != FORMAT
        or type(data["database_major"]) is not int
        or data["database_major"] != database_major
    ):
        raise ValueError("incompatible database backup")
    archive_version = data["version"]
    if (
        not isinstance(archive_version, str)
        or not re.fullmatch(VERSION, archive_version)
    ):
        raise ValueError("invalid archive SFX version")
    if archive_version != expected_version:
        before = tuple(map(int, archive_version.split(".")))
        after = tuple(map(int, expected_version.split(".")))
        raise IncompatibleVersion("newer" if before > after else "older")
    if not isinstance(data["source_backup_id"], str):
        raise ValueError("invalid source backup ID")
    if not re.fullmatch(BACKUP_ID, data["source_backup_id"]):
        raise ValueError("invalid source backup ID")
    if not isinstance(data["created_at"], str):
        raise ValueError("invalid backup timestamp")
    created = datetime.fromisoformat(data["created_at"])
    if created.utcoffset() != timezone.utc.utcoffset(created):
        raise ValueError("backup timestamp must use UTC")
    return data


def extract(archive, directory, expected_version, database_major,
            limit):
    """Extract only known regular members, with a total output ceiling."""
    if limit <= 0:
        raise ValueError("invalid output limit")
    directory.mkdir(mode=0o700)
    try:
        seen = set()
        remaining = limit
        # The exporter uses ordinary short regular tar entries. Read
        # headers ourselves before allowing any PAX/long-name expansion
        # (tarfile's streaming parser otherwise processes those first).
        with gzip.open(archive, "rb") as source:
            while True:
                header = source.read(512)
                if header == bytes(512):
                    if source.read(512) != bytes(512):
                        raise ValueError("invalid tar end record")
                    trailing = source.read(10241)
                    if len(trailing) > 10240 or any(trailing):
                        raise ValueError("unexpected tar trailer")
                    if source.read(1):
                        raise ValueError("tar trailer exceeds limit")
                    break
                if len(header) != 512:
                    raise ValueError("truncated tar header")
                member = tarfile.TarInfo.frombuf(
                    header, encoding="ascii", errors="strict"
                )
                name = member.name
                if (
                    name not in MEMBERS or name in seen
                    or member.type not in {tarfile.REGTYPE, tarfile.AREGTYPE}
                    or member.linkname or member.sparse
                    or member.size <= 0 or member.size > remaining
                    or (name != "postgres.dump" and member.size > 4096)
                ):
                    raise ValueError("invalid database archive member")
                size = member.size
                with (directory / name).open("xb") as output:
                    while size:
                        chunk = source.read(min(size, 1024 * 1024))
                        if not chunk:
                            raise ValueError("truncated database member")
                        output.write(chunk)
                        size -= len(chunk)
                padding = (-member.size) % 512
                if source.read(padding) != bytes(padding):
                    raise ValueError("invalid database member padding")
                remaining -= member.size
                seen.add(name)
        if seen != set(MEMBERS):
            raise ValueError("incomplete database archive")
        manifest = "".join(
            f"{digest(directory / name)}  {name}\n"
            for name in MEMBERS[:2]
        )
        if (directory / MEMBERS[2]).read_bytes() != manifest.encode():
            raise ValueError("database payload checksum mismatch")
        with (directory / MEMBERS[0]).open("rb") as dump:
            if dump.read(5) != b"PGDMP":
                raise ValueError("expected a PostgreSQL custom dump")
        return verify_metadata(
            directory / MEMBERS[1], expected_version, database_major
        )
    except BaseException:
        shutil.rmtree(directory)
        raise


class ImportState:
    """Single-use state, called only under the managed release lock."""

    def __init__(self, home):
        self.home = home
        self.path = home / "shared" / "initial-import.json"

    def _sync_directory(self):
        fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _write(self, data, *, initial=False):
        fd, name = tempfile.mkstemp(dir=self.path.parent)
        temp = Path(name)
        try:
            with os.fdopen(fd, "w") as output:
                json.dump(data, output, sort_keys=True)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            if initial:
                os.link(temp, self.path)
            else:
                os.replace(temp, self.path)
            self._sync_directory()
        finally:
            temp.unlink(missing_ok=True)

    def begin(self, version, source, config_hash, source_fenced):
        for path in (
            self.home / "current", self.path,
            self.home / "shared/release.env",
            self.home / "shared/compose-project",
            self.home / "update.state",
        ):
            if path.exists() or path.is_symlink():
                raise ValueError("initial import requires a fresh home")
        for name in ("releases", "packages", "backups"):
            directory = self.home / name
            if directory.is_symlink() or (
                directory.exists() and any(directory.iterdir())
            ):
                raise ValueError("initial import requires empty release dirs")
        if not source_fenced:
            raise ValueError("old server shutdown must be confirmed")
        if not (
            re.fullmatch(VERSION, version)
            and re.fullmatch(r"[0-9a-f]{40}", source)
            and re.fullmatch(r"[0-9a-f]{64}", config_hash)
        ):
            raise ValueError("invalid commissioning binding")
        self._write({
            "version": version, "source": source,
            "config_hash": config_hash, "source_fenced": True,
            "state": "pending",
        }, initial=True)

    def advance(self, before, after):
        if (before, after) not in {
            ("pending", "validated"), ("validated", "committed"),
        }:
            raise ValueError("invalid commissioning transition")
        flags = os.O_RDONLY | os.O_NOFOLLOW
        with os.fdopen(os.open(self.path, flags), "r") as input_file:
            info = os.fstat(input_file.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o077
            ):
                raise ValueError("invalid commissioning state file")
            data = json.load(input_file)
        if data.get("state") != before:
            raise ValueError("unexpected commissioning state")
        data["state"] = after
        self._write(data)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    unpack = commands.add_parser("extract")
    unpack.add_argument("archive", type=Path)
    unpack.add_argument("destination", type=Path)
    unpack.add_argument("--expected-version", required=True)
    unpack.add_argument("--database-major", type=int, required=True)
    unpack.add_argument("--limit", type=int, required=True)
    begin = commands.add_parser("begin")
    begin.add_argument("home", type=Path)
    begin.add_argument("version")
    begin.add_argument("source")
    begin.add_argument("config_hash")
    begin.add_argument("--confirm-source-stopped", action="store_true")
    advance = commands.add_parser("advance")
    advance.add_argument("home", type=Path)
    advance.add_argument("before")
    advance.add_argument("after")
    args = parser.parse_args()
    try:
        if args.command == "extract":
            extract(
                args.archive, args.destination, args.expected_version,
                args.database_major, args.limit,
            )
        elif args.command == "begin":
            ImportState(args.home).begin(
                args.version, args.source, args.config_hash,
                args.confirm_source_stopped,
            )
        else:
            ImportState(args.home).advance(args.before, args.after)
    except IncompatibleVersion as exc:
        message = (
            "Архив создан более новой версией SFX. "
            "Сначала установите совместимую версию."
            if str(exc) == "newer"
            else "Переход со старой версии архива ещё не квалифицирован. "
            "Установите совместимую версию SFX, затем обновитесь."
        )
        raise SystemExit("[EFHC] " + message) from None
    except (ValueError, OSError, tarfile.TarError, EOFError):
        # Do not expose archive content or application configuration.
        raise SystemExit("[EFHC] Database import validation failed.") from None


if __name__ == "__main__":
    main()
