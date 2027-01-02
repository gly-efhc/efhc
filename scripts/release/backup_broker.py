#!/usr/bin/env python3
"""Host-only encrypted archive broker. No arbitrary command/path/restore API."""

import argparse
import datetime as dt
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler
import json
import os
import pwd
from pathlib import Path
import re
import shutil
import signal
import socket
import socketserver
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid
import zipfile


BACKUP_ID = re.compile(
    r"efhc-recovery-([0-9]{8}T[0-9]{6}Z)-"
    r"[a-zA-Z0-9]{1,64}\.tar\.gz\.enc"
)
PACKAGE = re.compile(r"EFHC_Bot_v([0-9]{1,6}(?:_[0-9]{1,6}){1,2}(?:_0[0-9]{3})?)\.zip")
SHA256 = re.compile(r"[0-9a-f]{64}")
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
CHUNK = 1024 * 1024
MIB = 1024 * 1024
JOB_LIMIT = 128
JOB_TTL = 48 * 3600
EXPORT_TTL = 3600
TIMEOUT = 2 * 3600
_DRIVE_RELOAD_MARKER = Path("/run/efhc-storage/.drive-reload")


def drive_reload_requested(marker=_DRIVE_RELOAD_MARKER, *, owner=0):
    """Root-authored PID/starttime lease; no client-supplied shutdown command."""
    try:
        info = marker.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner
                or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > 80):
            return False
        fd = os.open(marker, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "r", encoding="ascii") as handle:
            value = handle.read(81)
        start = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
        return value == f"{os.getpid()}:{start}\n"
    except (OSError, ValueError, IndexError, UnicodeError):
        return False


class Rejected(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def reject(status, code):
    raise Rejected(status, code)


def clock():
    return time.time()


def timestamp(identifier):
    match = BACKUP_ID.fullmatch(identifier)
    if not match:
        reject(404, "BACKUP_NOT_FOUND")
    try:
        return dt.datetime.strptime(
            match.group(1), "%Y%m%dT%H%M%SZ"
        ).replace(tzinfo=dt.timezone.utc).isoformat()
    except ValueError:
        reject(404, "BACKUP_NOT_FOUND")


def job_id(value):
    if not isinstance(value, str):
        reject(400, "INVALID_REQUEST")
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        reject(400, "INVALID_REQUEST")
    if str(parsed) != value or parsed.version != 4:
        reject(400, "INVALID_REQUEST")
    return value


def checked_dir(path, owner, private=True):
    info = path.lstat()
    forbidden = 0o077 if private else 0o022
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != owner
            or info.st_mode & forbidden or path.resolve() != path):
        raise ValueError("untrusted directory")
    return path


def private_file(path, owner, limit=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner
                or info.st_mode & 0o077 or info.st_nlink != 1
                or (limit is not None and info.st_size > limit)):
            raise ValueError("untrusted file")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def atomic_json(path, value):
    fd, name = tempfile.mkstemp(prefix=".job.", dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(value, out, sort_keys=True, separators=(",", ":"))
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
        dfd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        temp.unlink(missing_ok=True)


def read_digest(path, basename, owner):
    with private_file(path, owner, 256) as f:
        line = f.read().decode("ascii")
    if not line.endswith("\n") or len(line.splitlines()) != 1:
        raise ValueError("invalid checksum")
    digest, sep, name = line[:-1].partition("  ")
    if not sep or not SHA256.fullmatch(digest) or name != basename:
        raise ValueError("invalid checksum")
    return digest


def digest_file(f):
    return hashlib.file_digest(f, "sha256").hexdigest()


def copy_limited(source, dest, limit):
    digest = hashlib.sha256()
    total = 0
    while block := source.read(CHUNK):
        total += len(block)
        if total > limit:
            raise ValueError("archive exceeds limit")
        if dest is not None:
            dest.write(block)
        digest.update(block)
    return digest.hexdigest()


def run_output(argv, *, source=None, destination=None, limit=65536, timeout=TIMEOUT):
    """Fixed trusted argv only; bounded output, process group timeout."""
    with subprocess.Popen(
        argv, stdin=source if source is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        start_new_session=True,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C",
             "LC_ALL": "C", "HOME": pwd.getpwuid(os.geteuid()).pw_dir},
    ) as process:
        def kill():
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        timer = threading.Timer(timeout, kill)
        timer.daemon = True
        timer.start()
        try:
            if process.stdout is None:
                raise ValueError("process output unavailable")
            if destination is None:
                data = process.stdout.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("process output exceeds limit")
            else:
                data = copy_limited(process.stdout, destination, limit)
            if process.wait(timeout=max(1, timeout)) != 0:
                raise ValueError("operation failed")
            return data
        finally:
            timer.cancel()
            if process.poll() is None:
                kill()
                process.wait()



def _host_cpu():
    # /proc/stat counters on the host, guest time already in user.
    with open("/proc/stat", encoding="ascii") as stream:
        first = stream.readline(4096).split()
        if first[0] != "cpu" or len(first) < 9:
            raise ValueError("cpu counters unavailable")
        values = [int(value) for value in first[1:9]]
        count = 0
        for row in stream:
            if re.match(r"^cpu[0-9]+ ", row):
                count += 1
            else:
                break
    if not 0 < count <= 65536 or min(values) < 0:
        raise ValueError("cpu counters unavailable")
    return sum(values), values[3] + values[4], count


def _host_memory():
    fields = {}
    wanted = {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}
    with open("/proc/meminfo", encoding="ascii") as stream:
        for row in stream:
            name, _, value = row.partition(":")
            if name not in wanted:
                continue
            number, unit = value.split()
            if unit != "kB":
                raise ValueError("invalid memory unit")
            fields[name] = int(number) * 1024
    result = {}
    for key, total_key, available_key in (
        ("ram", "MemTotal", "MemAvailable"),
        ("swap", "SwapTotal", "SwapFree"),
    ):
        total = fields.get(total_key)
        free = fields.get(available_key)
        if (
            total is not None and free is not None
            and 0 <= free <= total <= 2**63 - 1 and total > 0
        ):
            result[key] = {
                "total_bytes": str(total),
                "used_bytes": str(total - free),
                "available_bytes": str(free),
            }
    return result


def host_runtime_metrics():
    """Host-only proc reads, solely for an authenticated live request."""
    values = {}
    try:
        first_total, first_idle, count = _host_cpu()
        time.sleep(0.25)
        total, idle, final_count = _host_cpu()
        elapsed, idle_elapsed = total - first_total, idle - first_idle
        if count == final_count and elapsed > 0 and 0 <= idle_elapsed <= elapsed:
            values.update(
                cpu_cores=count,
                cpu_percent=round((elapsed - idle_elapsed) * 100 / elapsed, 1),
            )
    except (OSError, ValueError, IndexError):
        pass
    try:
        values.update(_host_memory())
    except (OSError, ValueError):
        pass
    return {
        "source": "vps_host",
        "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "available": bool(values),
        **values,
    }


def host_service_states(project):
    """Only managed Compose services; never inspect Config.Env."""
    if project is None or PROJECT.fullmatch(project) is None:
        return {"services": []}
    docker = ["docker", "--host", "unix:///var/run/docker.sock"]
    ids = run_output(docker + [
        "ps", "-aq", "--no-trunc", "--filter",
        "label=com.docker.compose.project=" + project,
    ], limit=2048, timeout=2).decode("ascii").splitlines()
    if len(ids) > 20 or any(
        CONTAINER_ID.fullmatch(identifier) is None for identifier in ids
    ):
        raise ValueError("invalid service identifiers")
    if not ids:
        return {"services": []}
    template = (
        '[{{json (index .Config.Labels "com.docker.compose.project")}},'
        '{{json (index .Config.Labels "com.docker.compose.service")}},'
        '{{json .State.Status}},{{json .RestartCount}},'
        '{{json .State.StartedAt}}]'
    )
    rows = run_output(docker + [
        "container", "inspect", "--format", template, *ids,
    ], limit=8192, timeout=2).decode("ascii").splitlines()
    allowed = {"backend", "frontend", "scheduler", "db", "proxy"}
    states = {
        "created", "running", "paused", "restarting",
        "removing", "exited", "dead",
    }
    services = {}
    for row in rows:
        owner, name, state, restarts, started = json.loads(row)
        if owner != project or name not in allowed:
            continue
        if (
            name in services or state not in states
            or type(restarts) is not int or not 0 <= restarts <= 2**53 - 1
            or not isinstance(started, str)
        ):
            raise ValueError("invalid service state")
        started_at = None
        if not started.startswith("0001-01-01"):
            observed = dt.datetime.fromisoformat(started)
            if observed.tzinfo is None:
                raise ValueError("invalid service start")
            started_at = observed.isoformat()
        services[name] = {
            "name": name, "state": state, "restart_count": restarts,
            "started_at": started_at,
        }
    return {"services": [services[name] for name in sorted(services)]}


def host_backend_image(project, container_id):
    """Actual image of the authenticated managed backend only."""
    if (not isinstance(project, str) or PROJECT.fullmatch(project) is None
            or not isinstance(container_id, str)
            or CONTAINER_ID.fullmatch(container_id) is None):
        return {}
    template = (
        '[{{json .Id}},'
        '{{json (index .Config.Labels "com.docker.compose.project")}},'
        '{{json (index .Config.Labels "com.docker.compose.service")}},'
        '{{json .State.Running}},{{json .State.Status}},'
        '{{json .Image}},{{json .Config.Image}}]'
    )
    rows = run_output([
        "docker", "--host", "unix:///var/run/docker.sock",
        "container", "inspect", "--format", template, container_id,
    ], limit=1024, timeout=2).decode("ascii").splitlines()
    if len(rows) != 1:
        return {}
    row = json.loads(rows[0])
    if not isinstance(row, list) or len(row) != 7:
        return {}
    actual, owner, service, running, state, image, tag = row
    if (actual != container_id or owner != project or service != "backend"
            or running is not True or state != "running"
            or not isinstance(image, str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", image) is None
            or not isinstance(tag, str)):
        return {}
    source = re.fullmatch(r"efhc-backend:([0-9a-f]{40})", tag)
    if source is None:
        return {}
    return {"source_sha": source.group(1), "image_digest": image}


def extract_db_payload(archive, scratch, limit):
    """Equivalent full manifest verification without materializing release.env."""
    expected_simple = {"MANIFEST.sha256", "postgres.dump", "release.env"}
    seen = {}
    manifest = None
    package = None
    package_sidecar = None
    total = 0
    with tarfile.open(archive, "r|gz") as source:
        for member in source:
            name = member.name
            if (not member.isfile() or name in seen or len(seen) >= 5
                    or member.size < 0):
                raise ValueError("invalid recovery member")
            if name not in expected_simple and not (
                PACKAGE.fullmatch(name) or (
                    name.endswith(".sha256") and PACKAGE.fullmatch(name[:-7])
                )
            ):
                raise ValueError("unexpected recovery path")
            total += member.size
            if total > limit:
                raise ValueError("unpacked archive exceeds limit")
            stream = source.extractfile(member)
            if stream is None:
                raise ValueError("invalid archive member")
            with stream:
                if name == "MANIFEST.sha256":
                    if member.size > 2048:
                        raise ValueError("invalid manifest")
                    manifest = stream.read().decode("ascii")
                    seen[name] = None
                elif name == "postgres.dump":
                    with (scratch / "postgres.dump").open("xb") as out:
                        seen[name] = copy_limited(stream, out, member.size)
                elif name == "release.env":
                    seen[name] = copy_limited(stream, None, member.size)
                elif name.endswith(".zip"):
                    if package is not None or member.size > 512 * MIB:
                        raise ValueError("invalid release package")
                    package = name
                    with (scratch / name).open("xb") as out:
                        seen[name] = copy_limited(stream, out, member.size)
                else:
                    if package_sidecar is not None or member.size > 256:
                        raise ValueError("invalid package checksum")
                    package_sidecar = stream.read()
                    seen[name] = hashlib.sha256(package_sidecar).hexdigest()
    if package is None or set(seen) != expected_simple | {package, package + ".sha256"}:
        raise ValueError("incomplete archive")
    if manifest != "".join(
        f"{seen[name]}  {name}\n"
        for name in ("postgres.dump", "release.env", package, package + ".sha256")
    ):
        raise ValueError("inner checksum mismatch")
    if package_sidecar != f"{seen[package]}  {package}\n".encode():
        raise ValueError("release ZIP checksum mismatch")
    with zipfile.ZipFile(scratch / package) as z:
        versions = [m for m in z.infolist() if m.filename == "VERSION"]
        if len(versions) != 1 or versions[0].file_size > 64:
            raise ValueError("invalid release VERSION")
        version = z.read(versions[0]).decode("ascii").strip()
        markers = [m for m in z.infolist() if m.filename == "backend/EFHC_PACKAGE_SERIES"]
        suffix = ""
        if markers:
            if len(markers) != 1 or markers[0].file_size != 5:
                raise ValueError("invalid release series")
            series = z.read(markers[0]).decode("ascii")
            if series == "0000\n" or not re.fullmatch(r"0[0-9]{3}\n", series):
                raise ValueError("invalid release series")
            if not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", version):
                raise ValueError("invalid series semantic version")
            suffix = "_" + series.strip()
    if (not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){1,2}", version)
            or version.replace(".", "_") + suffix != PACKAGE.fullmatch(package).group(1)):
        raise ValueError("release version mismatch")
    return version


class Repository:
    def __init__(self, home, *, owner=0):
        self.owner = owner
        self.home = checked_dir(home, owner)
        self.backups = checked_dir(home / "backups", owner)
        self.shared = checked_dir(home / "shared", owner)
        self.state = self.backups / ".broker"
        self.state.mkdir(mode=0o700, exist_ok=True)
        checked_dir(self.state, owner)

    def metadata(self, identifier):
        created = timestamp(identifier)
        try:
            checksum = read_digest(
                self.backups / (identifier + ".sha256"), identifier, self.owner
            )
            with private_file(self.backups / identifier, self.owner) as f:
                size = os.fstat(f.fileno()).st_size
            if size <= 0:
                raise ValueError("empty artifact")
        except (OSError, ValueError):
            reject(404, "BACKUP_NOT_FOUND")
        return {"id": identifier, "created_at": created,
                "size_bytes": size, "sha256": checksum}

    def history(self):
        items = []
        for path in sorted(self.backups.iterdir(), reverse=True):
            if BACKUP_ID.fullmatch(path.name):
                try:
                    items.append(self.metadata(path.name))
                except Rejected:
                    continue
                if len(items) == 10:
                    break
        return items

    def open_full(self, identifier):
        entry = self.metadata(identifier)
        try:
            f = private_file(self.backups / identifier, self.owner)
        except (OSError, ValueError):
            reject(404, "BACKUP_NOT_FOUND")
        try:
            if (os.fstat(f.fileno()).st_size != entry["size_bytes"]
                    or digest_file(f) != entry["sha256"]):
                reject(409, "BACKUP_INTEGRITY_FAILED")
            f.seek(0)
            return f, identifier, entry["size_bytes"], entry["sha256"]
        except BaseException:
            f.close()
            raise

    def script(self, basename):
        # The active managed release is operator-controlled. No request
        # supplies either a script name or a shell fragment.
        current = self.home / "current"
        active = current.resolve(strict=True)
        releases = self.home / "releases"
        checked_dir(releases, self.owner)
        if not current.is_symlink() or active.parent != releases:
            raise ValueError("invalid active release")
        checked_dir(active, self.owner, private=False)
        source = active / "scripts" / "release" / basename
        for directory in (source.parent.parent, source.parent):
            checked_dir(directory, self.owner, private=False)
        info = source.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.owner
                or info.st_mode & 0o022):
            raise ValueError("untrusted active script")
        return source

    def create(self):
        probe = run_output(
            ["/usr/bin/bash", str(self.script("backup_capacity_probe.sh"))],
            limit=2048, timeout=90,
        )
        match = re.search(rb"(?m)^EFHC_CAPACITY ([0-9]+) ([0-9]+)$", probe)
        if not match:
            raise ValueError("backup capacity unavailable")
        required = 5 * sum(int(v) for v in match.groups()) + 256 * MIB
        if shutil.disk_usage(self.backups).free < required:
            reject(409, "INSUFFICIENT_STORAGE")
        output = run_output(
            ["/usr/bin/bash", str(self.script("backup_postgres.sh"))]
        )
        prefix = f"[EFHC] Encrypted recovery backup verified: {self.backups}/"
        ids = [
            line.removeprefix(prefix)
            for line in output.decode("utf-8", "strict").splitlines()
            if line.startswith(prefix)
        ]
        if len(ids) != 1 or not BACKUP_ID.fullmatch(ids[0]):
            raise ValueError("backup completion not verified")
        f, _, _, _ = self.open_full(ids[0])
        f.close()
        return ids[0]

    def export_database(self, identifier, identifier_job):
        # Lock the same managed lifecycle lock; no running export during
        # update/backup. The info script runs while this lock is held.
        lock_fd = os.open(
            self.home / "update.lock",
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600,
        )
        with os.fdopen(lock_fd, "r+b") as lock:
            info = os.fstat(lock.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.owner
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise ValueError("untrusted lifecycle lock")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                reject(409, "BACKUP_BUSY")
            return self._export_locked(identifier, identifier_job)

    def _export_locked(self, identifier, identifier_job):
        source, _, size, _ = self.open_full(identifier)
        key = self.shared / "backup.key"
        with source, private_file(key, self.owner, 1024 * 1024) as key_file:
            if os.fstat(key_file.fileno()).st_size < 32:
                raise ValueError("invalid recovery key")
            budget = shutil.disk_usage(self.state).free - 64 * MIB
            if size > budget // 4:
                reject(409, "INSUFFICIENT_STORAGE")
            limit = budget // 4
            with tempfile.TemporaryDirectory(prefix=".export.", dir=self.state) as folder:
                scratch = Path(folder)
                gnupg = scratch / "gnupg"
                gnupg.mkdir(mode=0o700)
                try:
                    gpg = [
                        "/usr/bin/gpg", "--no-options", "--homedir", str(gnupg),
                        "--batch", "--quiet", "--pinentry-mode", "loopback",
                        "--passphrase-file", str(key), "--no-symkey-cache",
                    ]
                    # Decrypt into root-private scratch; never consume on failure.
                    archive = scratch / "recovery.tar.gz"
                    with archive.open("xb") as out:
                        run_output(gpg + ["--decrypt"], source=source,
                                   destination=out, limit=limit)
                    version = extract_db_payload(archive, scratch, limit)
                    dump = scratch / "postgres.dump"
                    with dump.open("rb") as f:
                        listing = run_output(
                            ["/usr/bin/bash", str(self.script("backup_dump_info.sh"))],
                            source=f, limit=2 * MIB, timeout=300,
                        )
                    match = re.search(
                        rb"(?m)^;[ \t]+Dumped from database version:\s+([0-9]{1,3})(?:[.\s]|$)",
                        listing,
                    )
                    if not match:
                        raise ValueError("database version unproven")
                    metadata = {
                        "format": "EFHC_DB_BACKUP", "version": version,
                        "database_major": int(match.group(1)),
                        "created_at": timestamp(identifier), "source_backup_id": identifier,
                    }
                    meta = scratch / "metadata.json"
                    meta.write_text(json.dumps(metadata, sort_keys=True) + "\n")
                    names = ["postgres.dump", "metadata.json"]
                    manifest = scratch / "MANIFEST.sha256"
                    entries = []
                    for name in names:
                        with (scratch / name).open("rb") as f:
                            entries.append(f"{digest_file(f)}  {name}\n")
                    manifest.write_text("".join(entries), encoding="ascii")
                    plaintext = scratch / "database.tar.gz"
                    with tarfile.open(plaintext, "w:gz", compresslevel=1) as tar:
                        for name in names + ["MANIFEST.sha256"]:
                            tar.add(scratch / name, arcname=name, recursive=False)
                    if plaintext.stat().st_size > limit:
                        reject(409, "INSUFFICIENT_STORAGE")
                    with plaintext.open("rb") as f:
                        plain_digest = digest_file(f)
                        f.seek(0)
                        encrypted = scratch / "database.tar.gz.enc"
                        # The publisher must not rely on the process umask:
                        # this file is moved out of the private scratch directory.
                        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                        with os.fdopen(os.open(encrypted, flags, 0o600), "wb") as out:
                            os.fchmod(out.fileno(), 0o600)
                            run_output(
                                gpg + ["--cipher-algo", "AES256", "--compress-algo",
                                       "none", "--s2k-digest-algo", "SHA256",
                                       "--symmetric", "--output", "-"],
                                source=f, destination=out, limit=limit,
                            )
                    # Verify decryption and all bytes before publish.
                    class Sink:
                        @staticmethod
                        def write(_):
                            return None
                    with private_file(encrypted, self.owner) as f:
                        actual = run_output(gpg + ["--decrypt"], source=f,
                                            destination=Sink(), limit=limit)
                        if actual != plain_digest:
                            raise ValueError("database export verification failed")
                        f.seek(0)
                        digest = digest_file(f)
                    size = encrypted.stat().st_size
                    target = self.state / (identifier_job + ".enc")
                    os.replace(encrypted, target)
                    return size, digest
                finally:
                    # Do not leak per-export agent processes or cached state.
                    try:
                        run_output(
                            ["/usr/bin/gpgconf", "--homedir", str(gnupg),
                             "--kill", "gpg-agent"], limit=2048, timeout=15,
                        )
                    except (OSError, ValueError, subprocess.SubprocessError):
                        pass


    def open_export(self, identifier, size, digest):
        try:
            f = private_file(self.state / (job_id(identifier) + ".enc"), self.owner)
        except (OSError, ValueError):
            reject(404, "EXPORT_EXPIRED")
        try:
            if os.fstat(f.fileno()).st_size != size or digest_file(f) != digest:
                reject(409, "BACKUP_INTEGRITY_FAILED")
            f.seek(0)
            return f
        except BaseException:
            f.close()
            raise


class Jobs:
    """Bounded durable jobs, one worker and no automatic replay."""
    def __init__(self, repository, now=clock):
        self.repo = repository
        self.now = now
        self.lock = threading.RLock()
        self.jobs = {}
        for path in self.repo.state.glob("*.json"):
            try:
                identifier = job_id(path.stem)
                with private_file(path, self.repo.owner, 8192) as f:
                    task = json.load(f)
                if (task["id"] != identifier or task["state"] not in
                        {"queued", "running", "ready", "failed"}):
                    raise ValueError("invalid job state")
                self.jobs[identifier] = task
            except (OSError, ValueError, KeyError, TypeError, Rejected):
                # Root-controlled state corruption must not cause replay.
                raise ValueError("job state invalid") from None
        if len(self.jobs) > JOB_LIMIT:
            raise ValueError("job state limit exceeded")
        for task in self.jobs.values():
            if task["state"] in {"queued", "running"}:
                self.change(task, "failed", "INTERRUPTED")
        # A SIGKILL can leave root-only decrypted scratch. Recover it at
        # startup, after the exclusive broker lock and before serving clients.
        for path in self.repo.state.glob(".export.*"):
            if path.is_symlink() or not path.is_dir():
                raise ValueError("untrusted export scratch")
            checked_dir(path, self.repo.owner)
            shutil.rmtree(path)
        for path in self.repo.state.glob(".job.*"):
            if path.is_symlink() or not path.is_file():
                raise ValueError("untrusted state scratch")
            path.unlink()
        self.clean()

    def save(self, task):
        atomic_json(self.repo.state / (task["id"] + ".json"), task)

    def clean(self):
        with self.lock:
            now = self.now()
            for identifier, task in list(self.jobs.items()):
                age = now - task["updated_at"]
                if task["state"] in {"queued", "running"}:
                    continue
                export = self.repo.state / (identifier + ".enc")
                if task["kind"] == "database" and age >= EXPORT_TTL:
                    export.unlink(missing_ok=True)
                    if task["state"] == "ready":
                        task["state"] = "failed"
                        task["error_code"] = "EXPORT_EXPIRED"
                        self.save(task)
                if age >= JOB_TTL:
                    export.unlink(missing_ok=True)
                    (self.repo.state / (identifier + ".json")).unlink()
                    del self.jobs[identifier]
            # Remove orphan ciphertext left before durable state commit.
            for path in self.repo.state.glob("*.enc"):
                if path.stem not in self.jobs:
                    path.unlink(missing_ok=True)

    def change(self, task, state, error=None, **values):
        task.update(values, state=state, error_code=error, updated_at=self.now())
        self.save(task)

    @staticmethod
    def public(task):
        data = {
            key: task.get(key) for key in (
                "id", "state", "kind", "backup_id", "size_bytes",
                "sha256", "error_code",
            )
        }
        data["filename"] = None
        if task["state"] == "ready":
            data["filename"] = (
                task["backup_id"] if task["kind"] == "full"
                else f"efhc-database-{task['id']}.tar.gz.enc"
            )
        return data

    def active(self):
        with self.lock:
            self.clean()
            return next((
                self.public(task) for task in self.jobs.values()
                if task["state"] in {"queued", "running"}
            ), None)

    def get(self, identifier):
        with self.lock:
            self.clean()
            task = self.jobs.get(job_id(identifier))
            if task is None:
                reject(404, "JOB_NOT_FOUND")
            return self.public(task)

    def submit(self, payload):
        if not isinstance(payload, dict) or set(payload) != {
            "request_id", "kind", "backup_id"
        }:
            reject(400, "INVALID_REQUEST")
        identifier = job_id(payload["request_id"])
        kind = payload["kind"]
        target = payload["backup_id"]
        if kind not in ("full", "database") or (
            target is not None and not isinstance(target, str)
        ):
            reject(400, "INVALID_REQUEST")
        if target is not None:
            timestamp(target)
        with self.lock:
            if drive_reload_requested():
                reject(409, "BACKUP_MAINTENANCE")
            self.clean()
            existing = self.jobs.get(identifier)
            if existing:
                if existing["kind"] != kind or existing["requested_backup_id"] != target:
                    reject(409, "IDEMPOTENCY_CONFLICT")
                return self.public(existing)
            if (len(self.jobs) >= JOB_LIMIT or any(
                t["state"] in {"queued", "running"} for t in self.jobs.values()
            )):
                reject(409, "BACKUP_BUSY")
            if target is not None:
                self.repo.metadata(target)
            task = {
                "id": identifier, "kind": kind,
                "requested_backup_id": target, "backup_id": target,
                "state": "queued", "size_bytes": None, "sha256": None,
                "error_code": None, "updated_at": self.now(),
            }
            self.save(task)
            self.jobs[identifier] = task
            result = self.public(task)
            worker = threading.Thread(target=self.execute, args=(identifier,), daemon=True)
            worker.start()
            return result

    def execute(self, identifier):
        with self.lock:
            task = self.jobs[identifier]
            self.change(task, "running")
            kind = task["kind"]
            target = task["requested_backup_id"]
        try:
            if target is None:
                target = self.repo.create()
            if kind == "full":
                f, _, size, checksum = self.repo.open_full(target)
                f.close()
            else:
                size, checksum = self.repo.export_database(target, identifier)
            with self.lock:
                self.change(task, "ready", backup_id=target,
                            size_bytes=size, sha256=checksum)
        except Exception as exc:
            error = (
                exc.code if isinstance(exc, Rejected) and exc.code in {
                    "BACKUP_BUSY", "BACKUP_NOT_FOUND", "BACKUP_INTEGRITY_FAILED",
                    "INSUFFICIENT_STORAGE",
                } else "BACKUP_FAILED"
            )
            with self.lock:
                self.change(task, "failed", error, backup_id=target)

    def download(self, identifier):
        with self.lock:
            task = self.get(identifier)
            if task["state"] != "ready":
                reject(409, "JOB_NOT_READY")
            kind = task["kind"]
            identifier_backup = task["backup_id"]
            size = task["size_bytes"]
            digest = task["sha256"]
        if kind == "database":
            f = self.repo.open_export(identifier, size, digest)
            return f, f"efhc-database-{identifier}.tar.gz.enc", size, digest
        return self.repo.open_full(identifier_backup)


def seed_latest_drive_backup(repository):
    """Queue only the newest already verified full generation after consent."""
    try:
        items = repository.history()
        if not items:
            return
        run_output(
            ["/usr/bin/python3", str(repository.script("backup_drive_enqueue.py")), items[0]["id"]],
            limit=2048,
        )
    except (Rejected, OSError, ValueError, subprocess.TimeoutExpired):
        # No account/credential/path/exception value in logs.
        print("[EFHC] Google Drive initial copy pending; local backup preserved.", file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "EFHC"
    sys_version = ""

    def setup(self):
        self.request.settimeout(30)
        super().setup()

    def log_message(self, *_):
        return None

    def send_json(self, status, payload):
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        # Do not echo malformed paths, headers, or payload.
        self.send_json(code, {"error_code": "INVALID_REQUEST"})

    def stream(self, artifact, send_body=True):
        stream, filename, size, digest = artifact
        with stream:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("X-Checksum-SHA256", digest)
            self.send_header("Content-Length", str(size))
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            if not send_body:
                return
            try:
                remaining = size
                while remaining > 0:
                    block = stream.read(min(CHUNK, remaining))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
            except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
                pass

    def parse_body(self):
        if self.headers.get("Transfer-Encoding") or (
            self.headers.get_content_type() != "application/json"
        ):
            reject(400, "INVALID_REQUEST")
        values = self.headers.get_all("Content-Length") or []
        if len(values) != 1 or not re.fullmatch(r"[0-9]{1,4}", values[0]):
            reject(400, "INVALID_REQUEST")
        size = int(values[0])
        if not 0 < size <= 4096:
            reject(400, "INVALID_REQUEST")
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate request key")
                result[key] = value
            return result
        try:
            return json.loads(self.rfile.read(size).decode("utf-8"),
                              object_pairs_hook=unique)
        except (ValueError, UnicodeError):
            reject(400, "INVALID_REQUEST")

    def do_GET(self):
        try:
            if self.path == "/telemetry/runtime":
                self.send_json(200, host_runtime_metrics())
            elif self.path == "/telemetry/services":
                self.send_json(200, host_service_states(self.server.project))
            elif self.path == "/telemetry/backend-image":
                self.send_json(200, host_backend_image(
                    self.server.project, self.server.container_id,
                ))
            elif self.path == "/backup/status":
                self.send_json(200, {"available": True, "active_job": self.server.jobs.active()})
            elif self.path == "/backup/backups":
                self.send_json(200, {"items": self.server.jobs.repo.history()})
            elif match := re.fullmatch(r"/backup/jobs/([0-9a-f-]{36})(/download)?", self.path):
                identifier, download = match.groups()
                if download:
                    self.stream(self.server.jobs.download(identifier))
                else:
                    self.send_json(200, self.server.jobs.get(identifier))
            elif match := re.fullmatch(r"/backup/backups/([A-Za-z0-9_.-]{1,128})/full", self.path):
                self.stream(self.server.jobs.repo.open_full(match.group(1)))
            else:
                reject(404, "NOT_FOUND")
        except Rejected as exc:
            self.send_json(exc.status, {"error_code": exc.code})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except (OSError, ValueError):
            self.send_json(503, {"error_code": "BACKUP_UNAVAILABLE"})

    def do_HEAD(self):
        try:
            if match := re.fullmatch(r"/backup/jobs/([0-9a-f-]{36})/download", self.path):
                self.stream(self.server.jobs.download(match.group(1)), send_body=False)
            elif match := re.fullmatch(r"/backup/backups/([A-Za-z0-9_.-]{1,128})/full", self.path):
                self.stream(self.server.jobs.repo.open_full(match.group(1)), send_body=False)
            else:
                reject(404, "NOT_FOUND")
        except Rejected as exc:
            self.send_json(exc.status, {"error_code": exc.code})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except (OSError, ValueError):
            self.send_json(503, {"error_code": "BACKUP_UNAVAILABLE"})

    def do_POST(self):
        try:
            if self.path in {
                "/backup/drive/status", "/backup/drive/start", "/backup/drive/callback",
                "/backup/drive/confirm", "/backup/drive/disconnect",
            }:
                from backup_drive_relay import DriveRelayError, request_worker
                try:
                    payload = self.parse_body()
                    if not Path("/etc/efhc-drive-enabled").exists():
                        if self.path == "/backup/drive/status":
                            self.send_json(200, {"state": "not_configured"})
                        else:
                            self.send_json(503, {"error_code": "DRIVE_WORKER_UNAVAILABLE"})
                        return
                    response = request_worker(self.path.rsplit("/", 1)[1], payload)
                    if self.path == "/backup/drive/confirm" and response.get("state") == "connected":
                        # A single confirmed account seeds only the latest
                        # verified local artifact without holding the UI or
                        # admitting an arbitrary file/path parameter.
                        threading.Thread(target=seed_latest_drive_backup,
                                         args=(self.server.jobs.repo,), daemon=True).start()
                    self.send_json(200, response)
                except DriveRelayError as exc:
                    self.send_json(exc.status, {"error_code": exc.code})
                return
            if self.path != "/backup/jobs":
                reject(404, "NOT_FOUND")
            self.send_json(202, self.server.jobs.submit(self.parse_body()))
        except Rejected as exc:
            self.send_json(exc.status, {"error_code": exc.code})
        except (OSError, ValueError):
            self.send_json(503, {"error_code": "BACKUP_UNAVAILABLE"})


def cgroup_matches(pid, container_id):
    lines = Path(f"/proc/{pid}/cgroup").read_text().splitlines()
    return any(
        part in {container_id, f"docker-{container_id}.scope"}
        for line in lines for part in line.rsplit(":", 1)[-1].split("/")
    )


def backend_process_matches(pid, uid, gid, container_id):
    """Only the previously verified init PID; no new Docker authority."""
    try:
        status = Path(f"/proc/{pid}/status").read_text().splitlines()
        values = {
            name: int(line.split()[2])
            for line in status for name in ("Uid", "Gid")
            if line.startswith(name + ":")
        }
        return (
            pid > 0 and values == {"Uid": uid, "Gid": gid}
            and cgroup_matches(pid, container_id)
        )
    except (OSError, ValueError, IndexError):
        return False


def peer_is_backend(conn, uid, gid, container_id):
    """Linux host credentials and cgroup must match the managed backend."""
    try:
        pid, actual_uid, actual_gid = struct.unpack(
            "3i", conn.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
            ),
        )
        if pid <= 0 or actual_uid != uid or actual_gid != gid:
            return False
        # Docker's cgroupfs and systemd drivers both include the full
        # container ID (not a user-controlled substring or PID namespace ID).
        return cgroup_matches(pid, container_id)
    except (OSError, ValueError, struct.error):
        return False


class Broker(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address, jobs, uid, gid, container_id, backend_pid=None,
                 project=None):
        self.jobs = jobs
        self.uid = uid
        self.gid = gid
        self.container_id = container_id
        self.backend_pid = backend_pid
        self.project = project
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(str(address), Handler, bind_and_activate=False)

    def backend_current(self):
        return self.backend_pid is None or backend_process_matches(
            self.backend_pid, self.uid, self.gid, self.container_id
        )

    def verify_request(self, request, _address):
        return self.backend_current() and peer_is_backend(
            request, self.uid, self.gid, self.container_id
        )

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, _request, _address):
        # Never print exception context/paths or request data.
        return None

    def service_actions(self):
        # Periodic retention even when no browser is open.
        self.jobs.clean()
        # Explicit signed Drive setup can request a graceful idle restart.
        # The PID/starttime marker never matches the replacement process.
        if drive_reload_requested() and self.jobs.active() is None:
            raise OSError("approved idle broker reload")
        # A recreated container is never trusted through an old socket.
        # Finish an existing bounded job, then exit for the systemd restart.
        if not self.backend_current() and self.jobs.active() is None:
            raise OSError("managed backend identity changed")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--peer-uid", required=True, type=int)
    parser.add_argument("--peer-gid", required=True, type=int)
    parser.add_argument("--container-id", required=True)
    parser.add_argument("--backend-pid", required=True, type=int)
    args = parser.parse_args()
    if (os.geteuid() != 0 or not PROJECT.fullmatch(args.project)
            or args.peer_uid <= 0 or args.peer_gid <= 0
            or not CONTAINER_ID.fullmatch(args.container_id)
            or not backend_process_matches(
                args.backend_pid, args.peer_uid, args.peer_gid, args.container_id
            )):
        raise SystemExit("Invalid backup broker configuration")
    repo = Repository(Path("/opt/efhc"))
    base = checked_dir(Path("/run/efhc-storage"), 0, private=False)
    directory = checked_dir(base / args.project, 0, private=False)
    address = directory / "backup.sock"
    if len(os.fsencode(address)) > 107:
        raise SystemExit("Backup socket path too long")
    # Ensure only one active host worker; never unlink a live socket.
    fd = os.open(repo.state / "broker.lock",
                 os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if address.exists() or address.is_symlink():
            info = address.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0:
                raise ValueError("untrusted socket path")
            address.unlink()
        jobs = Jobs(repo)
        with Broker(
            address, jobs, args.peer_uid, args.peer_gid, args.container_id,
            backend_pid=args.backend_pid, project=args.project,
        ) as server:
            try:
                server.server_bind()
                os.chown(address, 0, args.peer_gid)
                os.chmod(address, 0o660)
                server.server_activate()
                server.serve_forever(poll_interval=5)
            finally:
                address.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, Rejected):
        raise SystemExit("Backup broker unavailable") from None
