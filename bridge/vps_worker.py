#!/usr/bin/env python3
"""Restricted VPS-local EFHC Bridge worker; stdlib only, no shell transport.

The remote gateway accepts exactly one bounded JSON message on stdin. Every
privileged path, trust pin and executable is independently configured locally.
This module delegates installation/update to the canonical EFHC release tools.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time

CONFIG_PATH = Path("/etc/efhc-bridge/worker.json")
PYTHON = "/usr/bin/python3"
SYSTEMD_RUN = "/usr/bin/systemd-run"
MAX_COMMAND = 4096
MAX_OUTPUT = 65536
MAX_JOURNAL = 8 * 1024 * 1024
MAX_OPERATIONS = 4096
MAX_SFX = 600 * 1024 * 1024
PENDING_TIMEOUT = 180
RUNNING_TIMEOUT = 9000
ACTIONS = {"install", "update", "diagnose"}
ACTIVE = {"PENDING", "RUNNING", "RECONCILE_REQUIRED"}
STATES = ACTIVE | {"SUCCEEDED", "FAILED"}
OP_ID = re.compile(r"[0-9a-f]{32}")
TARGET_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
SHA40 = re.compile(r"[0-9a-f]{40}")
SHA64 = re.compile(r"[0-9a-f]{64}")
FINGERPRINT = re.compile(r"[0-9A-F]{40}")
SFX_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,150}\.run")
VERSION = r"[0-9]{1,6}(?:\.[0-9]{1,6}){1,2}"
SEMVER_PART = r"(?:0|[1-9][0-9]{0,5})"
NUMBERED_ID = rf"{SEMVER_PART}\.{SEMVER_PART}\.{SEMVER_PART}\.0(?!000)[0-9]{{3}}"
RELEASE_ID = rf"(?:{NUMBERED_ID}|{VERSION})"
INSPECT = re.compile(
    rf"\[EFHC\] Внутренний пакет проверен: ({RELEASE_ID}) \(([0-9a-f]{{40}})\)\. Сервер не изменён\."
)
IDENTITY = re.compile(
    rf"\[EFHC\] VERSION=({VERSION})(?: RELEASE_ID=({RELEASE_ID}))? SOURCE=([0-9a-f]{{40}})"
)
SERVICES = {"db", "migrate", "backend", "scheduler", "frontend", "proxy"}
ERROR_CODES = {
    "LAUNCH_UNCERTAIN", "WORKER_INTERRUPTED", "MAINTENANCE_LOCK_UNCERTAIN",
    "PRECHECK_FAILED", "MUTATION_UNCERTAIN", "READBACK_UNCERTAIN",
    "DIAGNOSE_FAILED",
}


class ProtocolError(ValueError):
    """Only a fixed code, never untrusted values or local paths."""


class CommandError(RuntimeError):
    """Local command failure. Its detail never crosses the gateway."""


def _strict_json(raw: bytes):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ProtocolError("INVALID_JSON")
            result[key] = value
        return result

    def invalid_constant(_):
        raise ProtocolError("INVALID_JSON")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                          parse_constant=invalid_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ProtocolError("INVALID_JSON") from exc


def _token(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def validate_request(request):
    if not isinstance(request, dict):
        raise ProtocolError("INVALID_REQUEST")
    action = request.get("action")
    fields = {"operation_id", "target_id", "action"}
    if not isinstance(action, str) or action not in ACTIONS:
        raise ProtocolError("INVALID_REQUEST")
    if action in {"install", "update"}:
        fields |= {"release_sha", "artifact_sha256"}
    if (set(request) != fields
            or not _token(request.get("operation_id"), OP_ID)
            or not _token(request.get("target_id"), TARGET_ID)):
        raise ProtocolError("INVALID_REQUEST")
    if action != "diagnose" and (
        not _token(request.get("release_sha"), SHA40)
        or not _token(request.get("artifact_sha256"), SHA64)
    ):
        raise ProtocolError("INVALID_REQUEST")
    return dict(request)


def validate_command(command):
    if not isinstance(command, dict):
        raise ProtocolError("INVALID_COMMAND")
    kind = command.get("command")
    if kind == "submit" and set(command) == {"command", "request"}:
        return {"command": "submit", "request": validate_request(command["request"])}
    if (kind == "status" and set(command) == {"command", "operation_id", "target_id"}
            and _token(command.get("operation_id"), OP_ID)
            and _token(command.get("target_id"), TARGET_ID)):
        return dict(command)
    raise ProtocolError("INVALID_COMMAND")


def parse_command(raw: bytes) -> dict:
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_COMMAND:
        raise ProtocolError("INVALID_COMMAND_SIZE")
    return validate_command(_strict_json(raw))


def _canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def _request_digest(request):
    return hashlib.sha256(_canonical_bytes(request)).hexdigest()


@dataclass(frozen=True)
class Config:
    target_id: str
    state_dir: Path
    inbox_dir: Path
    release_home: Path
    verifier: Path
    keyring: Path
    fingerprint: str
    install_env_file: Path | None = None

    def __post_init__(self):
        if not _token(self.target_id, TARGET_ID) or not _token(self.fingerprint, FINGERPRINT):
            raise ProtocolError("INVALID_LOCAL_CONFIG")
        paths = [self.state_dir, self.inbox_dir, self.release_home,
                 self.verifier, self.keyring]
        if self.install_env_file is not None:
            paths.append(self.install_env_file)
        if any(not isinstance(p, Path) or not p.is_absolute()
               or ".." in p.parts or str(p) == "/" for p in paths):
            raise ProtocolError("INVALID_LOCAL_CONFIG")
        roots = [self.state_dir, self.inbox_dir, self.release_home]
        if any(a == b or a in b.parents or b in a.parents
               for index, a in enumerate(roots) for b in roots[index + 1:]):
            raise ProtocolError("INVALID_LOCAL_CONFIG")
        if any(root == pin or root in pin.parents
               for root in roots for pin in paths[3:]):
            raise ProtocolError("INVALID_LOCAL_CONFIG")


def _trusted_stat(info, *, private=False, directory=False):
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & (0o077 if private else 0o022)):
        raise ProtocolError("UNTRUSTED_LOCAL_PATH")


def _trusted_directory(path, *, private=True):
    # All configured ancestors are operator-controlled. A root-owned sticky
    # system temp ancestor can only contain owner-controlled descendants.
    if path.resolve(strict=True) != path:
        raise ProtocolError("UNTRUSTED_LOCAL_PATH")
    _trusted_stat(path.lstat(), private=private, directory=True)
    for ancestor in path.parents:
        info = ancestor.lstat()
        if (not stat.S_ISDIR(info.st_mode)
                or info.st_uid not in (0, os.geteuid())
                or (info.st_mode & 0o022 and not (
                    info.st_uid == 0 and info.st_mode & stat.S_ISVTX
                ))):
            raise ProtocolError("UNTRUSTED_LOCAL_PATH")


@contextlib.contextmanager
def _private_input(path, limit, *, private=True):
    _trusted_directory(path.parent, private=False)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        _trusted_stat(info, private=private)
        if info.st_size > limit:
            raise ProtocolError("INPUT_TOO_LARGE")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream
    finally:
        os.close(fd)


def _read_file(path, limit, *, private=True):
    with _private_input(path, limit, private=private) as stream:
        value = stream.read(limit + 1)
    if len(value) > limit:
        raise ProtocolError("INPUT_TOO_LARGE")
    return value


def load_config(path=CONFIG_PATH):
    raw = _strict_json(_read_file(path, 16384))
    fields = {"target_id", "state_dir", "inbox_dir", "release_home",
              "verifier", "keyring", "fingerprint", "install_env_file"}
    if not isinstance(raw, dict) or set(raw) - fields or fields - set(raw) - {"install_env_file"}:
        raise ProtocolError("INVALID_LOCAL_CONFIG")
    try:
        return Config(
            target_id=raw["target_id"], state_dir=Path(raw["state_dir"]),
            inbox_dir=Path(raw["inbox_dir"]), release_home=Path(raw["release_home"]),
            verifier=Path(raw["verifier"]), keyring=Path(raw["keyring"]),
            fingerprint=raw["fingerprint"],
            install_env_file=Path(raw["install_env_file"]) if raw.get("install_env_file") else None,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ProtocolError("INVALID_LOCAL_CONFIG") from exc


@contextlib.contextmanager
def _flock(path, *, nonblocking=False):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        _trusted_stat(os.fstat(fd), private=True)
        fcntl.flock(fd, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        yield
    finally:
        os.close(fd)


def _atomic_write(path, data):
    if len(data) > MAX_JOURNAL:
        raise ProtocolError("JOURNAL_FULL")
    fd, name = tempfile.mkstemp(prefix=".state-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.lexists(name):
            os.unlink(name)


def _copy_input(source, destination, limit):
    digest = hashlib.sha256()
    remaining = limit
    with _private_input(source, limit) as inp, destination.open("xb") as out:
        destination.chmod(0o600)
        while data := inp.read(min(1024 * 1024, remaining + 1)):
            remaining -= len(data)
            if remaining < 0:
                raise ProtocolError("INPUT_TOO_LARGE")
            digest.update(data)
            out.write(data)
        out.flush()
        os.fsync(out.fileno())
    return digest.hexdigest()


def _safe_env(release_home):
    # No gateway caller variables, arbitrary PATH, tokens or config inheritance.
    return {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
            "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "HOME": "/root",
            "EFHC_RELEASE_HOME": str(release_home)}


def _run_command(argv, *, capture, timeout, env):
    """Bounded output / time; no shell, never expose external stdout/stderr."""
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, env=env, cwd="/",
                            close_fds=True, start_new_session=True)
    deadline = time.monotonic() + timeout
    try:
        output = bytearray()
        if capture:
            assert proc.stdout is not None
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise TimeoutError
                    data = os.read(proc.stdout.fileno(), min(8192, MAX_OUTPUT + 1 - len(output)))
                    if not data:
                        break
                    output.extend(data)
                    if len(output) > MAX_OUTPUT:
                        raise CommandError("OUTPUT_LIMIT")
        if proc.wait(timeout=max(0.0, deadline - time.monotonic())):
            raise CommandError("COMMAND_FAILED")
        return output.decode("utf-8", errors="strict")
    except (OSError, UnicodeError, TimeoutError, subprocess.SubprocessError,
            CommandError) as exc:
        # Mutation may have committed already; caller treats this as uncertain.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        raise CommandError("COMMAND_FAILED") from exc
    finally:
        if proc.stdout is not None:
            proc.stdout.close()


def _parse_inspect(output):
    matches = [INSPECT.fullmatch(line) for line in output.splitlines()]
    matches = [match for match in matches if match]
    if len(matches) != 1:
        raise ProtocolError("INSPECT_IDENTITY_UNPROVEN")
    return matches[0].groups()


def _semantic_version(release_id):
    if re.fullmatch(NUMBERED_ID, release_id):
        return release_id.rsplit(".", 1)[0]
    return release_id


def _parse_readback(output):
    identities = []
    services = {}
    update_states = []
    for line in output.splitlines():
        match = IDENTITY.fullmatch(line)
        if match:
            identities.append(match.groups())
            continue
        if line.startswith("[EFHC] UPDATE="):
            update_states.append(line.partition("=")[2])
            continue
        parts = line.split()
        if parts and parts[0] in SERVICES:
            if parts[0] in services or len(parts) not in (2, 3):
                raise ProtocolError("INVALID_READBACK")
            services[parts[0]] = tuple(parts[1:])
    if len(identities) != 1 or set(services) != SERVICES or len(update_states) > 1:
        raise ProtocolError("INVALID_READBACK")
    healthy = (
        all(services[name] == ("running", "healthy") for name in SERVICES - {"migrate"})
        and services["migrate"] == ("exited",)
        and (not update_states or update_states[0] in {
            "SUCCESS", "FAILED_BEFORE_COMMIT", "ROLLED_BACK"
        })
    )
    version, release_id, source = identities[0]
    if release_id is not None and _semantic_version(release_id) != version:
        raise ProtocolError("INVALID_READBACK")
    result = {"observed_release_sha": source, "observed_version": version,
              "health_ok": healthy}
    # Preserve the exact public shape of legacy journals and replies. A
    # numbered release is distinctly observable, never collapsed to SemVer.
    if release_id is not None and release_id != version:
        result["observed_release_id"] = release_id
    return result


class Worker:
    def __init__(self, config: Config, runner=None, launcher=None, clock=time.time):
        self.config = config
        self.clock = clock
        self.runner = runner or (
            lambda argv, *, capture, timeout: _run_command(
                argv, capture=capture, timeout=timeout, env=_safe_env(config.release_home)
            )
        )
        self.launcher = launcher or self._launch_systemd
        _trusted_directory(config.state_dir)
        self.journal = config.state_dir / "state.json"
        self.marker = config.state_dir / "journal-initialized"
        self.lock = config.state_dir / "state.lock"
        self.execution_lock = config.state_dir / "execution.lock"

    def _launch_systemd(self, operation_id):
        script = Path(__file__).resolve(strict=True)
        _trusted_directory(script.parent, private=False)
        _trusted_stat(script.lstat())
        argv = [
            SYSTEMD_RUN, "--no-block", "--collect",
            "--unit", "efhc-bridge-" + operation_id,
            "--property=Type=exec", "--property=RuntimeMaxSec=9000",
            "--property=UMask=0077", "--property=StandardOutput=null",
            "--property=StandardError=null", PYTHON, "-I", str(script), "--run-local", operation_id,
        ]
        _run_command(argv, capture=False, timeout=30,
                     env=_safe_env(self.config.release_home))

    def _read_journal(self):
        try:
            raw = _read_file(self.journal, MAX_JOURNAL)
        except FileNotFoundError:
            if os.path.lexists(self.marker):
                raise ProtocolError("JOURNAL_MISSING")
            return {"schema": 1, "active": None, "operations": {}}
        if _read_file(self.marker, 32) != b"EFHC_BRIDGE_JOURNAL\n":
            raise ProtocolError("JOURNAL_INVALID")
        state = _strict_json(raw)
        if (not isinstance(state, dict) or set(state) != {"schema", "active", "operations"}
                or state["schema"] != 1 or not isinstance(state["operations"], dict)
                or len(state["operations"]) > MAX_OPERATIONS):
            raise ProtocolError("JOURNAL_INVALID")
        active_records = []
        for opid, record in state["operations"].items():
            if not _token(opid, OP_ID) or not isinstance(record, dict):
                raise ProtocolError("JOURNAL_INVALID")
            request = validate_request(record.get("request"))
            if (request["operation_id"] != opid or request["target_id"] != self.config.target_id
                    or record.get("request_sha256") != _request_digest(request)
                    or record.get("status") not in STATES
                    or type(record.get("updated")) not in (int, float)
                    or not math.isfinite(record["updated"])
                    or record["updated"] < 0):
                raise ProtocolError("JOURNAL_INVALID")
            if record["status"] in ACTIVE:
                active_records.append(opid)
            if set(record) - {"request", "request_sha256", "status", "updated",
                               "error_code", "observed_release_sha", "observed_version",
                               "observed_release_id", "health_ok"}:
                raise ProtocolError("JOURNAL_INVALID")
            if "error_code" in record and record["error_code"] not in ERROR_CODES:
                raise ProtocolError("JOURNAL_INVALID")
            if "observed_release_sha" in record and not _token(record["observed_release_sha"], SHA40):
                raise ProtocolError("JOURNAL_INVALID")
            if "observed_version" in record and not _token(record["observed_version"], re.compile(VERSION)):
                raise ProtocolError("JOURNAL_INVALID")
            if "observed_release_id" in record and (
                    not _token(record["observed_release_id"], re.compile(NUMBERED_ID))
                    or _semantic_version(record["observed_release_id"]) != record.get("observed_version")
            ):
                raise ProtocolError("JOURNAL_INVALID")
            if "health_ok" in record and type(record["health_ok"]) is not bool:
                raise ProtocolError("JOURNAL_INVALID")
            if record["status"] == "SUCCEEDED":
                if not {"observed_release_sha", "observed_version", "health_ok"} <= record.keys():
                    raise ProtocolError("JOURNAL_INVALID")
                if request["action"] != "diagnose" and (
                    record["observed_release_sha"] != request["release_sha"]
                    or record["health_ok"] is not True
                ):
                    raise ProtocolError("JOURNAL_INVALID")
        if active_records != ([] if state["active"] is None else [state["active"]]):
            raise ProtocolError("JOURNAL_INVALID")
        return state

    def _save(self, state):
        data = _canonical_bytes(state) + b"\n"
        if len(data) > MAX_JOURNAL:
            raise ProtocolError("JOURNAL_FULL")
        if not os.path.lexists(self.marker):
            # A lost journal after any reservation must fail closed, not
            # silently recreate an empty replayable ledger.
            _atomic_write(self.marker, b"EFHC_BRIDGE_JOURNAL\n")
        _atomic_write(self.journal, data)

    @staticmethod
    def _public(record):
        return dict(record["request"], status=record["status"], **{
            key: record[key] for key in ("observed_release_sha", "observed_version",
                                         "observed_release_id", "health_ok", "error_code") if key in record
        })

    def _transition(self, state, opid, status, **details):
        record = state["operations"][opid]
        record.update(status=status, updated=self.clock(), **details)
        if status not in ACTIVE:
            state["active"] = None
        self._save(state)
        return self._public(record)

    def _expire(self, state):
        opid = state["active"]
        if opid is None:
            return
        record = state["operations"][opid]
        deadline = {"PENDING": PENDING_TIMEOUT, "RUNNING": RUNNING_TIMEOUT}.get(record["status"])
        if deadline is not None and self.clock() - record["updated"] >= deadline:
            self._transition(state, opid, "RECONCILE_REQUIRED",
                             error_code="WORKER_INTERRUPTED")

    def handle(self, command):
        command = validate_command(command)
        request = command.get("request")
        opid = request["operation_id"] if request else command["operation_id"]
        target = request["target_id"] if request else command["target_id"]
        if target != self.config.target_id:
            raise ProtocolError("TARGET_MISMATCH")
        with _flock(self.lock):
            state = self._read_journal()
            self._expire(state)
            existing = state["operations"].get(opid)
            if request is None:
                return (self._public(existing) if existing else
                        {"operation_id": opid, "target_id": target, "status": "NOT_FOUND"})
            if existing:
                if existing["request_sha256"] != _request_digest(request):
                    raise ProtocolError("OPERATION_ID_CONFLICT")
                return self._public(existing)
            if state["active"] is not None:
                raise ProtocolError("TARGET_MAINTENANCE_BUSY")
            if len(state["operations"]) >= MAX_OPERATIONS:
                raise ProtocolError("JOURNAL_FULL")
            state["active"] = opid
            state["operations"][opid] = {
                "request": request, "request_sha256": _request_digest(request),
                "status": "PENDING", "updated": self.clock(),
            }
            self._save(state)  # durable reservation BEFORE asking systemd
        try:
            self.launcher(opid)
        except Exception:
            with _flock(self.lock):
                state = self._read_journal()
                if state["operations"][opid]["status"] in {"PENDING", "RUNNING"}:
                    self._transition(state, opid, "RECONCILE_REQUIRED",
                                     error_code="LAUNCH_UNCERTAIN")
        return self.handle({"command": "status", "operation_id": opid, "target_id": target})

    def _updater(self):
        root = self.config.release_home
        _trusted_directory(root, private=False)
        _trusted_directory(root / "releases")
        current = root / "current"
        if not current.is_symlink():
            raise ProtocolError("ACTIVE_RELEASE_REQUIRED")
        active = current.resolve(strict=True)
        if active.parent != root / "releases":
            raise ProtocolError("INVALID_ACTIVE_RELEASE")
        _trusted_directory(active)
        updater = root / "bin" / "efhc-update"
        _trusted_directory(updater.parent)
        if not updater.is_symlink() or os.readlink(updater) != "../current/scripts/release/efhc-update":
            raise ProtocolError("INVALID_UPDATER")
        expected = active / "scripts" / "release" / "efhc-update"
        if updater.resolve(strict=True) != expected:
            raise ProtocolError("INVALID_UPDATER")
        _trusted_directory(expected.parent, private=False)
        info = expected.lstat()
        _trusted_stat(info)
        if not info.st_mode & stat.S_IXUSR:
            raise ProtocolError("INVALID_UPDATER")
        return str(updater)

    def _stage(self, request, directory):
        config = self.config
        _trusted_directory(config.inbox_dir)
        source = config.inbox_dir / request["artifact_sha256"]
        _trusted_directory(source)
        with os.scandir(source) as entries:
            names = []
            for entry in entries:
                names.append(entry.name)
                if len(names) > 3:
                    raise ProtocolError("INVALID_ARTIFACT_LAYOUT")
        runs = [name for name in names if SFX_NAME.fullmatch(name)]
        if len(runs) != 1:
            raise ProtocolError("INVALID_ARTIFACT_LAYOUT")
        name = runs[0]
        if set(names) != {name, name + ".sha256", name + ".sig"}:
            raise ProtocolError("INVALID_ARTIFACT_LAYOUT")
        artifact = directory / name
        checksum = directory / (name + ".sha256")
        signature = directory / (name + ".sig")
        digest = _copy_input(source / name, artifact, MAX_SFX)
        if digest != request["artifact_sha256"]:
            raise ProtocolError("ARTIFACT_DIGEST_MISMATCH")
        _copy_input(source / checksum.name, checksum, 512)
        if checksum.read_bytes() != f"{digest}  {name}\n".encode("ascii"):
            raise ProtocolError("ARTIFACT_DIGEST_MISMATCH")
        _copy_input(source / signature.name, signature, 1024 * 1024)
        if not signature.stat().st_size:
            raise ProtocolError("SIGNATURE_MISSING")
        # Independently provisioned verifier and keyring, never from the inbox.
        _trusted_directory(config.verifier.parent, private=False)
        _trusted_stat(config.verifier.lstat())
        _trusted_directory(config.keyring.parent, private=False)
        _trusted_stat(config.keyring.lstat())
        flags = ["--checksum", str(checksum), "--signature", str(signature),
                 "--keyring", str(config.keyring), "--fingerprint", config.fingerprint]
        return str(artifact), flags

    def _finish(self, opid, result, **details):
        with _flock(self.lock):
            state = self._read_journal()
            if state["active"] == opid and state["operations"][opid]["status"] == "RUNNING":
                self._transition(state, opid, result, **details)

    def run_local(self, operation_id):
        """Local systemd job only. A given operation enters execution once."""
        if not _token(operation_id, OP_ID):
            raise ProtocolError("INVALID_OPERATION_ID")
        with _flock(self.lock):
            state = self._read_journal()
            self._expire(state)
            record = state["operations"].get(operation_id)
            if (record is None or state["active"] != operation_id
                    or record["status"] != "PENDING"):
                return
            request = record["request"]
            self._transition(state, operation_id, "RUNNING")
        try:
            with _flock(self.execution_lock, nonblocking=True):
                self._execute(request)
        except BlockingIOError:
            self._finish(operation_id, "RECONCILE_REQUIRED",
                         error_code="MAINTENANCE_LOCK_UNCERTAIN")

    def _execute(self, request):
        opid = request["operation_id"]
        action = request["action"]
        if action == "diagnose":
            try:
                result = _parse_readback(self.runner([self._updater(), "diagnose"],
                                                    capture=True, timeout=120))
                self._finish(opid, "SUCCEEDED", **result)
            except Exception:
                self._finish(opid, "FAILED", error_code="DIAGNOSE_FAILED")
            return
        started = False
        readback = False
        try:
            config = self.config
            if action == "install":
                if os.path.lexists(config.release_home / "current") or config.install_env_file is None:
                    raise ProtocolError("INSTALL_NOT_ALLOWED")
                _trusted_directory(config.install_env_file.parent, private=False)
                _trusted_stat(config.install_env_file.lstat(), private=True)
                if os.path.lexists(config.release_home):
                    _trusted_directory(config.release_home, private=False)
                else:
                    _trusted_directory(config.release_home.parent, private=False)
            else:
                updater = self._updater()
            with tempfile.TemporaryDirectory(prefix=".operation-", dir=config.state_dir) as staging:
                artifact, flags = self._stage(request, Path(staging))
                inspected = self.runner([PYTHON, "-I", str(config.verifier),
                                         "inspect", artifact, *flags], capture=True, timeout=300)
                expected_release_id, source = _parse_inspect(inspected)
                if source != request["release_sha"]:
                    raise ProtocolError("RELEASE_SOURCE_MISMATCH")
                if action == "install":
                    argv = [PYTHON, "-I", str(config.verifier), "apply", artifact,
                            *flags, "--env-file", str(config.install_env_file)]
                else:
                    argv = [updater, "update", "--from", artifact, *flags]
                with _flock(self.lock):
                    state = self._read_journal()
                    if (state["active"] != opid
                            or state["operations"][opid]["status"] != "RUNNING"):
                        # A launch or external interruption was already
                        # classified as uncertain. Do not begin a new send.
                        return
                started = True
                self.runner(argv, capture=False, timeout=7200)
                readback = True
                result = _parse_readback(self.runner(
                    [self._updater(), "status"], capture=True, timeout=120))
                if (result["observed_release_sha"] != request["release_sha"]
                        or result.get("observed_release_id", result["observed_version"]) != expected_release_id
                        or result["health_ok"] is not True):
                    self._finish(opid, "RECONCILE_REQUIRED",
                                 error_code="READBACK_UNCERTAIN", **result)
                    return
                self._finish(opid, "SUCCEEDED", **result)
        except Exception:
            self._finish(opid, "RECONCILE_REQUIRED" if started else "FAILED",
                         error_code=("READBACK_UNCERTAIN" if readback else
                                     "MUTATION_UNCERTAIN" if started else "PRECHECK_FAILED"))


def _read_gateway_message():
    raw = bytearray()
    deadline = time.monotonic() + 10
    with selectors.DefaultSelector() as selector:
        selector.register(sys.stdin.fileno(), selectors.EVENT_READ)
        while len(raw) <= MAX_COMMAND:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise ProtocolError("INVALID_COMMAND")
            chunk = os.read(sys.stdin.fileno(), MAX_COMMAND + 1 - len(raw))
            if not chunk:
                break
            raw.extend(chunk)
    return bytes(raw)


def main():
    os.umask(0o077)
    try:
        worker = Worker(load_config())
        args = sys.argv[1:]
        if not args:  # forced SSH command invokes this exact no-argument gateway
            raw = _read_gateway_message()
            result = worker.handle(parse_command(raw))
            sys.stdout.buffer.write(_canonical_bytes(result) + b"\n")
        elif len(args) == 2 and args[0] == "--run-local" and os.geteuid() == 0:
            worker.run_local(args[1])
        else:
            raise ProtocolError("INVALID_COMMAND")
        return 0
    except Exception:
        # Never send exception detail, paths, command output, credentials or logs.
        sys.stderr.write("EFHC_BRIDGE_REQUEST_REJECTED\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
