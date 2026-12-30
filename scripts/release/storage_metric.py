#!/usr/bin/env python3
"""Host-only storage metrics; no database contents or app access."""
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path("/run/efhc-storage")
HOME = Path("/opt/efhc")
MAX_BYTES = 2**63 - 1
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}\Z")
CONTAINER = re.compile(r"[a-f0-9]{64}\Z")
LOCAL_FILESYSTEMS = {
    "ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "f2fs", "bcachefs",
}
DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]


class MetricUnavailable(Exception):
    pass


def command(args):
    # Do not inherit remote Docker context or print inspect output.
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}
    try:
        result = subprocess.run(
            args, env=env, check=True, timeout=10, capture_output=True,
            text=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise MetricUnavailable() from exc
    return result.stdout.strip()


def directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    info = os.fstat(fd)
    if info.st_uid != 0 or info.st_mode & 0o022:
        os.close(fd)
        raise MetricUnavailable()
    return fd


def project_name(home):
    base = directory(home)
    try:
        shared = os.open(
            "shared", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=base,
        )
        try:
            info = os.fstat(shared)
            if info.st_uid != 0 or info.st_mode & 0o077:
                raise MetricUnavailable()
            fd = os.open(
                "compose-project", os.O_RDONLY | os.O_NOFOLLOW
                | os.O_NONBLOCK, dir_fd=shared,
            )
            try:
                info = os.fstat(fd)
                if (
                    not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                    or info.st_mode & 0o077
                    or not 0 < info.st_size <= 129
                ):
                    raise MetricUnavailable()
                raw = os.read(fd, 130)
                if len(raw) != info.st_size:
                    raise MetricUnavailable()
                data = raw.decode("ascii").rstrip("\n")
            finally:
                os.close(fd)
        finally:
            os.close(shared)
    finally:
        os.close(base)
    if PROJECT.fullmatch(data) is None:
        raise MetricUnavailable()
    return data


def inspect_database(project):
    ids = command(DOCKER + [
        "ps", "--no-trunc", "--quiet", "--filter", "status=running",
        "--filter", f"label=com.docker.compose.project={project}",
        "--filter", "label=com.docker.compose.service=db",
    ]).splitlines()
    if len(ids) != 1 or CONTAINER.fullmatch(ids[0]) is None:
        raise MetricUnavailable()
    # Only the exact state, labels and mount metadata, not Config.Env.
    template = (
        '[{{json .Id}},{{json .State.Running}},'
        '{{json (index .Config.Labels "com.docker.compose.project")}},'
        '{{json (index .Config.Labels "com.docker.compose.service")}},'
        '{{json .Mounts}}]'
    )
    identity, running, owner, service, mounts = json.loads(command(
        DOCKER + ["container", "inspect", "--format", template, ids[0]]
    ))
    if (identity, running, owner, service) != (
        ids[0], True, project, "db",
    ):
        raise MetricUnavailable()
    matching = [
        mount for mount in mounts
        if mount.get("Destination") == "/var/lib/postgresql"
    ]
    name = f"{project}_efhc_postgres_data"
    if len(matching) != 1:
        raise MetricUnavailable()
    mount = matching[0]
    if (
        mount.get("Type") != "volume" or mount.get("Name") != name
        or mount.get("Driver") != "local" or mount.get("RW") is not True
    ):
        raise MetricUnavailable()
    # Refuse remote/plugin volume options without reading their values.
    template = (
        '[{{json .Name}},{{json .Driver}},{{json .Scope}},'
        '{{json .Mountpoint}},'
        '{{json (index .Labels "com.docker.compose.project")}},'
        '{{json (index .Labels "com.docker.compose.volume")}},'
        '{{len .Options}}]'
    )
    volume, driver, scope, point, label, logical, options = json.loads(
        command(DOCKER + [
            "volume", "inspect", "--format", template, name,
        ])
    )
    if (
        (volume, driver, scope, label, logical, options)
        != (name, "local", "local", project, "efhc_postgres_data", 0)
    ):
        raise MetricUnavailable()
    source = Path(mount["Source"])
    target = Path(point)
    if not source.is_absolute() or not target.is_absolute():
        raise MetricUnavailable()
    if source.resolve(strict=True) != target.resolve(strict=True):
        raise MetricUnavailable()
    if command(["findmnt", "--target", str(target), "--noheadings",
                "--output", "FSTYPE"]) not in LOCAL_FILESYSTEMS:
        raise MetricUnavailable()
    return identity, target


def observe(project):
    identity, target = inspect_database(project)
    fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        actual = os.fstat(fd)
        info = os.fstatvfs(fd)
        observed_at = datetime.now(timezone.utc).isoformat()
        confirmed = inspect_database(project)
        after = target.stat()
        if (
            confirmed != (identity, target)
            or (after.st_dev, after.st_ino)
            != (actual.st_dev, actual.st_ino)
        ):
            raise MetricUnavailable()
        unit = info.f_frsize
        total = info.f_blocks * unit
        occupied = (info.f_blocks - info.f_bfree) * unit
        available = info.f_bavail * unit
        reserved = (info.f_bfree - info.f_bavail) * unit
    finally:
        os.close(fd)
    if (
        any(not 0 <= size <= MAX_BYTES
            for size in (total, occupied, available, reserved))
        or occupied + available == 0
        or total != occupied + available + reserved
    ):
        raise MetricUnavailable()
    return {
        "schema": "efhc_storage_status",
        "source": "postgresql_volume",
        "observed_at": observed_at,
        "total_bytes": total,
        "occupied_bytes": occupied,
        "available_bytes": available,
        "reserved_bytes": reserved,
    }


def publish(home=HOME, output_root=ROOT):
    # Host root publishes; the application has a read-only mount.
    if os.geteuid() != 0:
        return False
    root_fd = project_fd = None
    temporary = None
    trusted = False
    try:
        project = project_name(home)
        root_fd = directory(output_root)
        project_fd = os.open(
            project, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=root_fd,
        )
        info = os.fstat(project_fd)
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise MetricUnavailable()
        trusted = True
        payload = json.dumps(
            observe(project), separators=(",", ":"), sort_keys=True
        ).encode("ascii")
        if not 0 < len(payload) <= 4096:
            raise MetricUnavailable()
        temporary = ".status-" + secrets.token_hex(8)
        fd = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | os.O_NOFOLLOW, 0o600, dir_fd=project_fd,
        )
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o644)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, "status.json",
                   src_dir_fd=project_fd, dst_dir_fd=project_fd)
        temporary = None
        os.fsync(project_fd)
        return True
    except (
        OSError, ValueError, TypeError, KeyError, AttributeError,
        RuntimeError, MetricUnavailable,
    ):
        # Failed observation cannot attest the previous mount.
        if trusted:
            try:
                os.unlink("status.json", dir_fd=project_fd)
            except OSError:
                pass
        return False
    finally:
        if project_fd is not None:
            if temporary is not None:
                try:
                    os.unlink(temporary, dir_fd=project_fd)
                except OSError:
                    pass
            os.close(project_fd)
        if root_fd is not None:
            os.close(root_fd)


if __name__ == "__main__":
    if len(sys.argv) != 1 or not publish():
        raise SystemExit("[EFHC] Storage metric unavailable.")
