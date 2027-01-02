#!/usr/bin/env python3
"""Root-only handoff of an already verified encrypted generation to Drive spool.

No network, decryption, key access, database access or local backup deletion.
The canonical backup routine ignores failures here and retains local copies.
"""
from __future__ import annotations

import hashlib
import fcntl
from contextlib import contextmanager
import os
from pathlib import Path
import pwd
import re
import secrets
import stat
import sys

_HOME = Path("/var/lib/efhc-drive")
_SOURCE = Path("/opt/efhc/backups")
_MARKER = Path("/etc/efhc-drive-enabled")
_NAME = re.compile(r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-[a-zA-Z0-9]{1,80}\.tar\.gz\.enc")
_RESERVE = 1024 * 1024 * 1024
_CHUNK = 1024 * 1024


class SpoolError(RuntimeError):
    pass


def _private_file(directory: int, name: str, uid: int) -> int:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid
            or info.st_mode & 0o077 or info.st_nlink != 1):
        os.close(fd)
        raise SpoolError("DRIVE_SPOOL_SOURCE_INVALID")
    return fd


def _dir(path: Path, uid: int) -> int:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    info = os.fstat(fd)
    if info.st_uid != uid or info.st_mode & 0o022:
        os.close(fd)
        raise SpoolError("DRIVE_SPOOL_PATH_INVALID")
    return fd


@contextmanager
def spool_lock(inbox: Path, worker_uid: int):
    directory = _dir(inbox, worker_uid)
    try:
        fd = _private_file(directory, ".spool.lock", worker_uid)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield directory
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def _write_spool(directory: int, name: str, uid: int, gid: int, write):
    temporary = ".pending-" + secrets.token_hex(16)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as target:
            write(target)
            target.flush()
            os.fsync(target.fileno())
            os.fchown(target.fileno(), uid, gid)
        try:
            os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        except FileExistsError:
            raise SpoolError("DRIVE_SPOOL_ALREADY_PRESENT") from None
    finally:
        os.unlink(temporary, dir_fd=directory)


def enqueue(name: str, source: Path, inbox: Path, worker_uid: int, worker_gid: int, *, source_owner: int = 0) -> None:
    if not _NAME.fullmatch(name):
        raise SpoolError("DRIVE_SPOOL_SOURCE_INVALID")
    src_dir = _dir(source, source_owner)
    try:
        with spool_lock(inbox, worker_uid) as dst_dir:
            with os.fdopen(_private_file(src_dir, name + ".sha256", source_owner), "rb") as sidecar:
                raw = sidecar.read(256)
                if sidecar.read(1):
                    raise SpoolError("DRIVE_SPOOL_SOURCE_INVALID")
            match = re.fullmatch(rb"([0-9a-f]{64})  " + re.escape(name.encode("ascii")) + rb"\n", raw)
            if not match:
                raise SpoolError("DRIVE_SPOOL_SOURCE_INVALID")
            with os.fdopen(_private_file(src_dir, name, source_owner), "rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                free = os.fstatvfs(dst_dir)
                if size < 1 or free.f_bavail * free.f_frsize < size + _RESERVE:
                    raise SpoolError("DRIVE_SPOOL_CAPACITY")
                checksum = match[1].decode("ascii")
                def copy(target):
                    digest = hashlib.sha256()
                    count = 0
                    while block := stream.read(_CHUNK):
                        count += len(block)
                        if count > size:
                            raise SpoolError("DRIVE_SPOOL_SOURCE_INVALID")
                        digest.update(block)
                        target.write(block)
                    if count != size or digest.hexdigest() != checksum:
                        raise SpoolError("DRIVE_SPOOL_SOURCE_INVALID")
                # Publish sidecar first and ciphertext last. Never overwrite
                # a queued generation or any canonical backup file.
                try:
                    _write_spool(dst_dir, name + ".sha256", worker_uid, worker_gid,
                                 lambda target: target.write(raw))
                except SpoolError as exc:
                    if str(exc) != "DRIVE_SPOOL_ALREADY_PRESENT":
                        raise
                    with os.fdopen(_private_file(dst_dir, name + ".sha256", worker_uid), "rb") as existing:
                        if existing.read(257) != raw:
                            raise SpoolError("DRIVE_SPOOL_SOURCE_INVALID") from None
                try:
                    _write_spool(dst_dir, name, worker_uid, worker_gid, copy)
                except SpoolError as exc:
                    if str(exc) != "DRIVE_SPOOL_ALREADY_PRESENT":
                        raise
                    with os.fdopen(_private_file(dst_dir, name, worker_uid), "rb") as existing:
                        digest = hashlib.file_digest(existing, "sha256").hexdigest()
                        if digest != checksum or os.fstat(existing.fileno()).st_size != size:
                            raise SpoolError("DRIVE_SPOOL_SOURCE_INVALID") from None
                os.fsync(dst_dir)
    finally:
        os.close(src_dir)


def main() -> int:
    if os.geteuid() != 0 or len(sys.argv) != 2:
        return 2
    if not _MARKER.exists():
        return 0
    try:
        marker = _MARKER.lstat()
        if not stat.S_ISREG(marker.st_mode) or marker.st_uid != 0 or marker.st_mode & 0o022:
            raise SpoolError("DRIVE_SPOOL_PATH_INVALID")
        user = pwd.getpwnam("efhc-drive")
        enqueue(sys.argv[1], _SOURCE, _HOME / "inbox", user.pw_uid, user.pw_gid)
        from backup_drive_relay import request_worker
        request_worker("wake", {})
        return 0
    except SpoolError as exc:
        print("[EFHC] Google Drive handoff: " + str(exc), file=sys.stderr)
    except (OSError, KeyError, RuntimeError):
        print("[EFHC] Google Drive handoff unavailable", file=sys.stderr)
    # A failed local enqueue is not erased by a later successful generation.
    # This non-secret, root-owned marker requires operator reconciliation.
    try:
        fd = os.open(_HOME / "status" / "spool-error", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "w") as flag:
            flag.write("DRIVE_PREVIOUS_SPOOL_FAILURE\\n")
            flag.flush()
            os.fsync(flag.fileno())
    except OSError:
        pass
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
