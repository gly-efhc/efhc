"""Small authenticated Bridge control plane. No network is used by its tests."""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import re
import selectors
import shlex
import socket
import stat
import subprocess
import tempfile
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator

MAX_BODY = 2048
MAX_REPLY = 4096
ACTIONS = {"install", "update", "diagnose"}
STATUSES = {"PENDING", "RUNNING", "SUCCEEDED", "FAILED", "RECONCILE_REQUIRED"}
ID = re.compile(r"[0-9a-f]{32}", re.ASCII)
TARGET = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", re.ASCII)
SHA = re.compile(r"[0-9a-f]{40}", re.ASCII)
DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", re.ASCII)
USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}", re.ASCII)
CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}", re.ASCII)
VERSION = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,12}){1,2}", re.ASCII)
SEMVER_PART = r"(?:0|[1-9][0-9]{0,5})"
NUMBERED_ID = re.compile(rf"{SEMVER_PART}\.{SEMVER_PART}\.{SEMVER_PART}\.0(?!000)[0-9]{{3}}", re.ASCII)


class Invalid(ValueError):
    """Invalid input; never include untrusted values in the message."""


class Uncertain(RuntimeError):
    """A transport outcome cannot establish the operation outcome."""


def match(pattern: re.Pattern[str], value: Any) -> bool:
    return type(value) is str and bool(pattern.fullmatch(value))


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise Invalid("duplicate field")
        result[key] = value
    return result


def decode(raw: bytes, limit: int) -> dict[str, Any]:
    if not raw or len(raw) > limit:
        raise Invalid("bad length")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(Invalid("bad number")))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Invalid("bad json") from exc
    if type(value) is not dict:
        raise Invalid("bad object")
    return value


def encode(value: dict[str, Any]) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def validate_request(value: dict[str, Any], target_id: str) -> dict[str, str]:
    base = {"operation_id", "target_id", "action"}
    if type(value.get("action")) is not str or value["action"] not in ACTIONS:
        raise Invalid("bad action")
    fields = base if value["action"] == "diagnose" else base | {"release_sha", "artifact_sha256"}
    if set(value) != fields or not match(ID, value.get("operation_id")):
        raise Invalid("bad fields")
    if not match(TARGET, value.get("target_id")) or value["target_id"] != target_id:
        raise Invalid("bad target")
    if value["action"] != "diagnose":
        if not match(SHA, value.get("release_sha")) or not match(DIGEST, value.get("artifact_sha256")):
            raise Invalid("bad digests")
    return {key: value[key] for key in sorted(fields)}


def validate_reply(value: dict[str, Any], envelope: dict[str, Any]) -> dict[str, Any]:
    submitting = envelope["command"] == "submit"
    request = envelope["request"] if submitting else envelope
    ident = {"operation_id", "target_id", "status"}
    if (value.get("operation_id") != request["operation_id"]
            or value.get("target_id") != request["target_id"]):
        raise Invalid("mismatched reply")
    state = value.get("status")
    if state == "NOT_FOUND" and not submitting and set(value) == ident:
        return value
    if type(state) is not str or state not in STATUSES:
        raise Invalid("bad status")
    allowed = ident | {"action", "release_sha", "artifact_sha256",
                       "observed_release_sha", "observed_version", "observed_release_id",
                       "health_ok", "error_code"}
    if not (ident | {"action"}) <= set(value) or set(value) - allowed:
        raise Invalid("bad reply fields")
    action = value["action"]
    if type(action) is not str or action not in ACTIONS:
        raise Invalid("bad reply action")
    if submitting and action != request["action"]:
        raise Invalid("mismatched action")
    if action != "diagnose":
        for field, pattern in (("release_sha", SHA), ("artifact_sha256", DIGEST)):
            if not match(pattern, value.get(field)):
                raise Invalid("missing reply digest")
            if submitting and value[field] != request[field]:
                raise Invalid("digest mismatch")
        if state == "SUCCEEDED" and (
            value.get("observed_release_sha") != value["release_sha"]
            or value.get("health_ok") is not True
        ):
            raise Invalid("unproven outcome")
    elif {"release_sha", "artifact_sha256"} & set(value):
        raise Invalid("unexpected digest")
    for field, pattern in (("observed_release_sha", SHA),
                           ("observed_version", VERSION), ("error_code", CODE)):
        if field in value and not match(pattern, value[field]):
            raise Invalid("invalid reply metadata")
    if "observed_release_id" in value and (
            not match(NUMBERED_ID, value["observed_release_id"])
            or value["observed_release_id"].rsplit(".", 1)[0] != value.get("observed_version")):
        raise Invalid("invalid numbered identity")
    if "health_ok" in value and type(value["health_ok"]) is not bool:
        raise Invalid("bad health")
    return value


def protected_file(value: str, *, private: bool) -> str:
    path = Path(value)
    if not path.is_absolute() or any(ch.isspace() or ch in "%\\\'\"" for ch in value):
        raise Invalid("configuration file path")
    try:
        st = path.lstat()
    except OSError as exc:
        raise Invalid("configuration file absent") from exc
    if (not stat.S_ISREG(st.st_mode) or st.st_uid not in {0, os.geteuid()}
            or st.st_mode & (0o077 if private else 0o022)):
        raise Invalid("configuration file permissions")
    return str(path)


@dataclass(frozen=True, repr=False)
class Config:
    target_id: str
    token: bytes
    host: str
    user: str
    port: int
    identity_file: str
    known_hosts: str
    timeout: float = 20.0

    @classmethod
    def from_env(cls) -> "Config":
        try:
            target = os.environ["BRIDGE_TARGET_ID"]
            raw_token = os.environ["BRIDGE_BEARER_TOKEN"]
            host = os.environ["BRIDGE_SSH_HOST"]
            user = os.environ["BRIDGE_SSH_USER"]
            port = int(os.environ.get("BRIDGE_SSH_PORT", "22"))
            if (not match(TARGET, target) or not match(HOST, host)
                    or not match(USER, user) or not 1 <= port <= 65535
                    or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", raw_token)):
                raise Invalid("configuration invalid")
            return cls(target, raw_token.encode("ascii"), host, user, port,
                       protected_file(os.environ["BRIDGE_IDENTITY_FILE"], private=True),
                       protected_file(os.environ["BRIDGE_KNOWN_HOSTS"], private=False))
        except (KeyError, ValueError, UnicodeError) as exc:
            raise Invalid("configuration invalid") from exc


def ssh_argv(config: Config) -> list[str]:
    return ["/usr/bin/ssh", "-F", "/dev/null", "-T",
            "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "UserKnownHostsFile=" + config.known_hosts,
            "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "UpdateHostKeys=no", "-o", "VerifyHostKeyDNS=no",
            "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
            "-o", "PasswordAuthentication=no", "-o", "KbdInteractiveAuthentication=no",
            "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no",
            "-o", "ControlMaster=no", "-o", "ProxyCommand=none",
            "-o", "ProxyJump=none", "-o", "ConnectTimeout=10",
            "-i", config.identity_file, "-p", str(config.port), "--",
            config.user + "@" + config.host, "efhc-bridge-gateway"]


def ssh_call(config: Config, envelope: dict[str, Any]) -> bytes:
    payload = encode(envelope)
    if len(payload) > MAX_BODY:
        raise Uncertain("transport input limit")
    proc = None
    try:
        proc = subprocess.Popen(ssh_argv(config), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                close_fds=True, env={"PATH": "/usr/bin:/bin", "LANG": "C"})
        assert proc.stdin is not None and proc.stdout is not None
        deadline = time.monotonic() + config.timeout
        proc.stdin.write(payload)
        proc.stdin.close()
        chunks = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise Uncertain("transport timeout")
                chunk = os.read(proc.stdout.fileno(), MAX_REPLY + 1 - len(chunks))
                if not chunk:
                    break
                chunks.extend(chunk)
                if len(chunks) > MAX_REPLY:
                    raise Uncertain("transport output limit")
        if proc.wait(timeout=max(0.001, deadline - time.monotonic())) != 0:
            raise Uncertain("transport failed")
        return bytes(chunks)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Uncertain("transport failed") from exc
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if proc.stdin is not None:
                proc.stdin.close()
            if proc.stdout is not None:
                proc.stdout.close()


Transport = Callable[[Config, dict[str, Any]], bytes]


def reconcile(request: dict[str, Any]) -> dict[str, str]:
    return {"operation_id": request["operation_id"], "target_id": request["target_id"],
            "status": "RECONCILE_REQUIRED", "error_code": "QUERY_SAME_OPERATION"}


def perform(config: Config, envelope: dict[str, Any], transport: Transport) -> tuple[int, dict[str, Any]]:
    request = envelope["request"] if envelope["command"] == "submit" else envelope
    try:
        result = validate_reply(decode(transport(config, envelope), MAX_REPLY), envelope)
    except (Invalid, Uncertain, OSError, subprocess.SubprocessError):
        return 503, reconcile(request)
    if result["status"] == "NOT_FOUND":
        return 404, result
    return (202 if result["status"] in {"PENDING", "RUNNING"} else 200), result


def authorized(token: bytes, headers: list[str]) -> bool:
    if len(headers) != 1 or not headers[0].startswith("Bearer "):
        return False
    try:
        supplied = headers[0][7:].encode("ascii")
    except UnicodeError:
        return False
    return len(supplied) <= 256 and hmac.compare_digest(token, supplied)


def make_handler(config: Config, transport: Transport = ssh_call) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "EFHC-Bridge/1"
        sys_version = ""

        def setup(self) -> None:
            self.request.settimeout(10.0)
            super().setup()

        def log_message(self, _format: str, *_args: Any) -> None:
            # Access logs would include request identifiers/URLs. Never echo headers or bodies.
            return

        def send_json(self, status: int, data: dict[str, Any]) -> None:
            body = encode(data)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def send_error(self, code: int, message: str | None = None,
                       explain: str | None = None) -> None:
            self.send_json(code, {"error": "INVALID_HTTP_REQUEST"})

        def auth(self) -> bool:
            if authorized(config.token, self.headers.get_all("Authorization", [])):
                return True
            self.send_json(401, {"error": "UNAUTHORIZED"})
            return False

        def do_GET(self) -> None:
            if self.path == "/health":
                self.send_json(200, {"status": "ok"})
                return
            if not self.auth():
                return
            prefix = "/operations/"
            operation_id = self.path[len(prefix):] if self.path.startswith(prefix) else ""
            if not match(ID, operation_id):
                self.send_json(404, {"error": "NOT_FOUND"})
                return
            envelope = {"command": "status", "operation_id": operation_id,
                        "target_id": config.target_id}
            self.send_json(*perform(config, envelope, transport))

        def do_POST(self) -> None:
            if not self.auth():
                return
            if self.path != "/operations":
                self.send_json(404, {"error": "NOT_FOUND"})
                return
            try:
                lengths = self.headers.get_all("Content-Length", [])
                if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,4}", lengths[0])
                        or self.headers.get_all("Transfer-Encoding", [])
                        or self.headers.get_all("Content-Type", []) != ["application/json"]):
                    raise Invalid("body framing")
                length = int(lengths[0])
                if not 0 < length <= MAX_BODY:
                    raise Invalid("body length")
                body = self.rfile.read(length)
                if len(body) != length:
                    raise Invalid("truncated body")
                request = validate_request(decode(body, MAX_BODY), config.target_id)
            except (Invalid, OSError):
                self.send_json(400, {"error": "INVALID_REQUEST"})
                return
            envelope = {"command": "submit", "request": request}
            self.send_json(*perform(config, envelope, transport))

    return Handler


def ssh_banner_reachable(host: str) -> bool:
    # A literal address avoids DNS resolution or address fallback retries.
    if "%" in host:
        raise Invalid("configuration invalid")
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise Invalid("configuration invalid") from exc
    family = socket.AF_INET if address.version == 4 else socket.AF_INET6
    deadline = time.monotonic() + 5.0
    try:
        with socket.socket(family, socket.SOCK_STREAM) as connection:
            connection.settimeout(5.0)
            connection.connect((str(address), 22))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            connection.settimeout(remaining)
            banner = connection.recv(255)
            line, separator, _ = banner.partition(b"\n")
            return bool(separator and line.startswith(b"SSH-2.0-"))
    except OSError:
        return False


BOOTSTRAP_SECRET = Path("/etc/secrets/efhc-bootstrap-key")
BOOTSTRAP_NATIVE_SECRET = Path("/opt/render/project/src/efhc-bootstrap-key")
MAX_BOOTSTRAP_KEY = 64 * 1024
MAX_PUBLIC_KEY = 16 * 1024
FINGERPRINT = re.compile(r"SHA256:[A-Za-z0-9+/]{43}", re.ASCII)
KEY_COMMAND_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C",
                   "SSH_ASKPASS_REQUIRE": "never"}


def public_fingerprint(public: bytes) -> str | None:
    if not 0 < len(public) <= MAX_PUBLIC_KEY:
        return None
    result = subprocess.run(["/usr/bin/ssh-keygen", "-lf", "-", "-E", "sha256"],
                            input=public, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=5, check=True,
                            env=KEY_COMMAND_ENV)
    lines = result.stdout.decode("ascii").splitlines()
    if len(lines) != 1:
        return None
    fields = lines[0].split()
    if len(fields) < 2 or not match(FINGERPRINT, fields[1]):
        return None
    return fields[1]


class BootstrapKeyError(RuntimeError):
    """Safe code only; never include key bytes or command output."""


def read_bootstrap_private() -> bytes:
    # Read only the two documented locations of this specific native secret.
    # Fall back only on absence, never on an unreadable or invalid primary.
    for path in (BOOTSTRAP_SECRET, BOOTSTRAP_NATIVE_SECRET):
        try:
            source = path.open("rb")
        except FileNotFoundError:
            continue
        except IsADirectoryError:
            raise BootstrapKeyError("NOT_REGULAR")
        except OSError:
            raise BootstrapKeyError("FILE_READ_FAILED")
        try:
            with source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise BootstrapKeyError("NOT_REGULAR")
                raw = source.read(MAX_BOOTSTRAP_KEY + 1)
        except OSError:
            raise BootstrapKeyError("FILE_READ_FAILED")
        break
    else:
        raise BootstrapKeyError("FILE_MISSING")

    if not raw:
        raise BootstrapKeyError("EMPTY")
    if len(raw) > MAX_BOOTSTRAP_KEY:
        raise BootstrapKeyError("TOO_LARGE")
    # Normalize only the private temporary copy, not the mounted secret.
    raw = raw.replace(b"\r\n", b"\n")
    if b"\r" in raw:
        raise BootstrapKeyError("FORMAT_UNKNOWN")
    raw = raw if raw.endswith(b"\n") else raw + b"\n"
    first = raw.partition(b"\n")[0]
    if (first.startswith((b"ssh-rsa ", b"ssh-ed25519 ", b"ssh-dss ",
                          b"ecdsa-sha2-", b"sk-")) or
            first in {b"-----BEGIN PUBLIC KEY-----", b"-----BEGIN RSA PUBLIC KEY-----",
                      b"---- BEGIN SSH2 PUBLIC KEY ----"}):
        raise BootstrapKeyError("FORMAT_PUBLIC")
    if first == b"-----BEGIN ENCRYPTED PRIVATE KEY-----":
        raise BootstrapKeyError("INTERRUPTED_OR_ENCRYPTED")
    if first.startswith(b"PuTTY-User-Key-File-"):
        raise BootstrapKeyError("FORMAT_UNSUPPORTED")
    private_armor = {
        b"-----BEGIN OPENSSH PRIVATE KEY-----": b"-----END OPENSSH PRIVATE KEY-----",
        b"-----BEGIN RSA PRIVATE KEY-----": b"-----END RSA PRIVATE KEY-----",
        b"-----BEGIN EC PRIVATE KEY-----": b"-----END EC PRIVATE KEY-----",
        b"-----BEGIN DSA PRIVATE KEY-----": b"-----END DSA PRIVATE KEY-----",
        b"-----BEGIN PRIVATE KEY-----": b"-----END PRIVATE KEY-----",
    }
    footer = private_armor.get(first)
    if footer is None:
        raise BootstrapKeyError("FORMAT_UNKNOWN")
    lines = raw.rstrip(b"\n").split(b"\n")
    if len(lines) < 3 or lines[-1] != footer:
        raise BootstrapKeyError("FORMAT_INCOMPLETE")

    return raw


@contextmanager
def verified_bootstrap_identity(expected: str) -> Iterator[str]:
    if not match(FINGERPRINT, expected):
        raise Invalid("configuration invalid")
    raw = read_bootstrap_private()
    with ExitStack() as stack:
        try:
            target = stack.enter_context(
                tempfile.NamedTemporaryFile(prefix="efhc-bootstrap-", mode="w+b"))
            os.fchmod(target.fileno(), 0o600)
            target.write(raw)
            target.flush()
        except OSError as exc:
            raise BootstrapKeyError("TEMP_COPY_FAILED") from exc
        try:
            result = subprocess.run(["/usr/bin/ssh-keygen", "-y", "-P", "",
                                     "-f", target.name], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    timeout=5, check=True, env=KEY_COMMAND_ENV)
        except subprocess.TimeoutExpired as exc:
            raise BootstrapKeyError("INTERRUPTED_OR_ENCRYPTED") from exc
        except FileNotFoundError as exc:
            raise BootstrapKeyError("KEYGEN_TOOL_MISSING") from exc
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise BootstrapKeyError("KEYGEN_FAILED") from exc
        try:
            observed = public_fingerprint(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise BootstrapKeyError("FINGERPRINT_FAILED") from exc
        if observed is None:
            raise BootstrapKeyError("FINGERPRINT_FAILED")
        if not hmac.compare_digest(observed, expected):
            raise BootstrapKeyError("MISMATCH")
        yield target.name


def bootstrap_key_check(expected: str) -> str:
    try:
        with verified_bootstrap_identity(expected):
            return "BRIDGE_BOOTSTRAP_KEY_MATCH"
    except BootstrapKeyError as exc:
        if str(exc) == "MISMATCH":
            return "BRIDGE_BOOTSTRAP_KEY_MISMATCH"
        return "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE " + str(exc)
    except OSError:
        return "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE TEMP_COPY_FAILED"



def scan_host_key(host: str) -> tuple[str, bytes] | None:
    # Candidate only; this transport does not authenticate the server.
    if "%" in host:
        raise Invalid("configuration invalid")
    try:
        address = str(ipaddress.ip_address(host))
    except ValueError as exc:
        raise Invalid("configuration invalid") from exc
    try:
        scan = subprocess.run(["/usr/bin/ssh-keyscan", "-t", "ed25519", "-T", "5",
                               address], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=6, check=True, env=KEY_COMMAND_ENV)
        if not 0 < len(scan.stdout) <= MAX_PUBLIC_KEY:
            return None
        lines = scan.stdout.decode("ascii").splitlines()
        if len(lines) != 1:
            return None
        fields = lines[0].split()
        if (len(fields) != 3 or fields[0] not in {address, f"[{address}]:22"}
                or fields[1] != "ssh-ed25519"):
            return None
        public = (" ".join(fields[1:]) + "\n").encode("ascii")
        fingerprint = public_fingerprint(public)
        return (fingerprint, public) if fingerprint is not None else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def observed_host_fingerprint(host: str) -> str | None:
    candidate = scan_host_key(host)
    return candidate[0] if candidate is not None else None


# This fixed command is an inventory only. No service invocation or file mutation.
BOOTSTRAP_READ_COMMAND = "/bin/sh -c " + shlex.quote(r"""
set -eu
set -f
PATH=/usr/sbin:/usr/bin:/sbin:/bin
LC_ALL=C
export PATH LC_ALL
os_id=$(awk -F= '$1=="ID" {gsub(/"/,"",$2); print $2; exit}' /etc/os-release)
os_version=$(awk -F= '$1=="VERSION_ID" {gsub(/"/,"",$2); print $2; exit}' /etc/os-release)
cpu_count=$(getconf _NPROCESSORS_ONLN)
cpu_model=$(awk -F: '$1 ~ /^model name[[:space:]]*$/ {sub(/^[[:space:]]*/,"",$2); print $2; exit}' /proc/cpuinfo)
ram_bytes=$(awk '$1=="MemTotal:" && $3=="kB" {printf "%.0f\n",$2*1024; exit}' /proc/meminfo)
set -- $(df -B1 --output=size,avail / | awk 'NR==2 {print $1,$2}')
[ "$#" -eq 2 ]
filesystem_total_bytes=$1
filesystem_available_bytes=$2
root_source=$(findmnt -n -o SOURCE --target /)
root_disk_bytes=$(lsblk -bsrn -o TYPE,SIZE -- "$root_source" 2>/dev/null |
    awk '$1=="disk" {n++; size=$2} END {if(n==1) print size; else print "UNKNOWN"}')
efhc_dir_present=0
efhc_current_present=0
docker_present=0
if [ -e /opt/efhc ] || [ -L /opt/efhc ]; then efhc_dir_present=1; fi
if [ -e /opt/efhc/current ] || [ -L /opt/efhc/current ]; then efhc_current_present=1; fi
if command -v docker >/dev/null 2>&1; then docker_present=1; fi
host_fingerprint=$(ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256 |
    awk 'NR==1 {print $2}')
printf '%s\n' "os_id=$os_id" "os_version=$os_version" "hostname=$(hostname)" \
    "cpu_count=$cpu_count" "cpu_model=$cpu_model" "ram_bytes=$ram_bytes" \
    "filesystem_total_bytes=$filesystem_total_bytes" \
    "filesystem_available_bytes=$filesystem_available_bytes" \
    "root_disk_bytes=$root_disk_bytes" "efhc_dir_present=$efhc_dir_present" \
    "efhc_current_present=$efhc_current_present" "docker_present=$docker_present" \
    "host_fingerprint=$host_fingerprint"
""")


class BootstrapSSHError(RuntimeError):
    """Safe fixed failure code for the one-shot diagnostic."""


def bootstrap_ssh_argv(host: str, identity: str, known_hosts: str) -> list[str]:
    return ["/usr/bin/ssh", "-F", "/dev/null", "-T",
            "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "HostKeyAlgorithms=ssh-ed25519",
            "-o", "UserKnownHostsFile=" + known_hosts,
            "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "UpdateHostKeys=no", "-o", "VerifyHostKeyDNS=no",
            "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
            "-o", "PasswordAuthentication=no", "-o", "KbdInteractiveAuthentication=no",
            "-o", "PreferredAuthentications=publickey",
            "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no",
            "-o", "ControlMaster=no", "-o", "ProxyCommand=none",
            "-o", "ProxyJump=none", "-o", "PermitLocalCommand=no",
            "-o", "RequestTTY=no", "-o", "ConnectionAttempts=1",
            "-o", "ConnectTimeout=5",
            "-i", identity, "-p", "22", "--", "root@" + host,
            BOOTSTRAP_READ_COMMAND]


def bootstrap_ssh_read(argv: list[str]) -> bytes:
    proc = None
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, close_fds=True,
                                env=KEY_COMMAND_ENV)
        assert proc.stdout is not None
        deadline = time.monotonic() + 15.0
        chunks = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise BootstrapSSHError("SSH_TIMEOUT")
                chunk = os.read(proc.stdout.fileno(), MAX_REPLY + 1 - len(chunks))
                if not chunk:
                    break
                chunks.extend(chunk)
                if len(chunks) > MAX_REPLY:
                    raise BootstrapSSHError("SSH_OUTPUT_LIMIT")
        code = proc.wait(timeout=max(0.001, deadline - time.monotonic()))
        if code == 255 or code < 0:
            raise BootstrapSSHError("SSH_AUTH_OR_TRANSPORT_FAILED")
        if code != 0:
            raise BootstrapSSHError("SSH_REMOTE_DIAGNOSTIC_FAILED")
        return bytes(chunks)
    except subprocess.TimeoutExpired as exc:
        raise BootstrapSSHError("SSH_TIMEOUT") from exc
    except FileNotFoundError as exc:
        raise BootstrapSSHError("SSH_TOOL_MISSING") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise BootstrapSSHError("SSH_TRANSPORT_FAILED") from exc
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if proc.stdout is not None:
                proc.stdout.close()


def validate_bootstrap_reply(raw: bytes) -> dict[str, Any]:
    fields = {"os_id", "os_version", "hostname", "cpu_count", "cpu_model",
              "ram_bytes", "filesystem_total_bytes", "filesystem_available_bytes",
              "root_disk_bytes", "efhc_dir_present", "efhc_current_present",
              "docker_present", "host_fingerprint"}
    if not 0 < len(raw) <= MAX_REPLY:
        raise Invalid("invalid diagnostics")
    try:
        lines = raw.decode("ascii").splitlines()
    except UnicodeError as exc:
        raise Invalid("invalid diagnostics") from exc
    values: dict[str, str] = {}
    for line in lines:
        name, separator, value = line.partition("=")
        if not separator or name not in fields or name in values:
            raise Invalid("invalid diagnostics")
        values[name] = value
    if set(values) != fields:
        raise Invalid("invalid diagnostics")
    patterns = {
        "os_id": r"[a-z0-9][a-z0-9_-]{0,63}",
        "os_version": r"[0-9][0-9.]{0,31}",
        "hostname": r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}",
        "cpu_model": r"[A-Za-z0-9][A-Za-z0-9 ._()+@/-]{0,159}",
    }
    for name, pattern in patterns.items():
        if not re.fullmatch(pattern, values[name], re.ASCII):
            raise Invalid("invalid diagnostics")
    if not match(FINGERPRINT, values["host_fingerprint"]):
        raise Invalid("invalid diagnostics")
    data: dict[str, Any] = dict(values)
    for name in ("cpu_count", "ram_bytes", "filesystem_total_bytes",
                 "filesystem_available_bytes", "root_disk_bytes"):
        if name == "root_disk_bytes" and values[name] == "UNKNOWN":
            data[name] = None
            continue
        if not re.fullmatch(r"[0-9]{1,19}", values[name], re.ASCII):
            raise Invalid("invalid diagnostics")
        number = int(values[name])
        minimum = 0 if name == "filesystem_available_bytes" else 1
        maximum = 4096 if name == "cpu_count" else 2**63 - 1
        if not minimum <= number <= maximum:
            raise Invalid("invalid diagnostics")
        data[name] = number
    if data["filesystem_available_bytes"] > data["filesystem_total_bytes"]:
        raise Invalid("invalid diagnostics")
    for name in ("efhc_dir_present", "efhc_current_present", "docker_present"):
        if values[name] not in {"0", "1"}:
            raise Invalid("invalid diagnostics")
        data[name] = values[name] == "1"
    if data["efhc_current_present"] and not data["efhc_dir_present"]:
        raise Invalid("invalid diagnostics")
    return data


def bootstrap_diagnose(expected: str, host: str,
                       host_pin: str) -> tuple[str, dict[str, Any] | None]:
    if not match(FINGERPRINT, expected) or not match(FINGERPRINT, host_pin) or "%" in host:
        raise Invalid("configuration invalid")
    try:
        address = str(ipaddress.ip_address(host))
    except ValueError as exc:
        raise Invalid("configuration invalid") from exc

    def failure(code: str) -> tuple[str, None]:
        return "BRIDGE_BOOTSTRAP_DIAGNOSE_FAILED " + code, None

    try:
        with verified_bootstrap_identity(expected) as identity:
            candidate = scan_host_key(address)
            if candidate is None:
                return failure("HOST_SCAN_UNAVAILABLE")
            observed, public = candidate
            if not hmac.compare_digest(observed, host_pin):
                return failure("HOST_PIN_MISMATCH")
            with tempfile.NamedTemporaryFile(prefix="efhc-known-hosts-", mode="w+b") as known:
                os.fchmod(known.fileno(), 0o600)
                known.write(address.encode("ascii") + b" " + public)
                known.flush()
                reply = bootstrap_ssh_read(bootstrap_ssh_argv(address, identity, known.name))
            try:
                data = validate_bootstrap_reply(reply)
            except Invalid:
                return failure("DIAG_RESPONSE_INVALID")
            if not hmac.compare_digest(data["host_fingerprint"], host_pin):
                return failure("HOST_READBACK_MISMATCH")
            return "BRIDGE_BOOTSTRAP_DIAGNOSE_PASS", data
    except BootstrapKeyError as exc:
        return failure("KEY_" + str(exc))
    except BootstrapSSHError as exc:
        return failure(str(exc))
    except OSError:
        return failure("TEMP_FILE_FAILED")



# Explicit one-shot host preparation; no request input or operator-provided command.
# The operation ID and installer source are immutable, with a separate status read.
_PREPARE_COMMON = r"""
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
LC_ALL=C
export PATH LC_ALL
umask 077
state=/var/lib/efhc-bootstrap-host-prepare-v1
unit=efhc-bootstrap-host-prepare-v1.service
write_state() {
    tmp=$(mktemp "$state/.status.XXXXXXXX")
    printf '%s\n' "$1" > "$tmp"
    sync -d "$tmp"
    mv -T -- "$tmp" "$state/status"
    sync -f "$state"
}
clean_baseline() {
    [ ! -e /opt/efhc ] && [ ! -L /opt/efhc ] &&
        ! command -v docker >/dev/null 2>&1 &&
        [ ! -e /var/lib/docker ] && [ ! -L /var/lib/docker ]
}
read_state() {
    if [ ! -e "$state" ] && [ ! -L "$state" ]; then
        printf '%s\n' NOT_STARTED
        return
    fi
    if [ ! -d "$state" ] || [ -L "$state" ] ||
        [ "$(stat -c '%u:%a' "$state")" != 0:700 ] ||
        [ ! -f "$state/status" ] || [ -L "$state/status" ] ||
        [ "$(stat -c '%u:%a' "$state/status")" != 0:600 ]; then
        printf '%s\n' RECONCILE_REQUIRED
        return
    fi
    # Read a bounded record only; the bridge validates the exact response.
    if [ "$(stat -c '%s' "$state/status")" -gt 256 ]; then
        printf '%s\n' RECONCILE_REQUIRED
        return
    fi
    status=$(cat "$state/status")
    case "$status" in
        PENDING|RUNNING)
            case "$(systemctl show "$unit" --property=ActiveState --value 2>/dev/null || true)" in
                activating|active) printf '%s\n' "$status";;
                *) printf '%s\n' RECONCILE_REQUIRED;;
            esac;;
        FAILED|RECONCILE_REQUIRED|SUCCEEDED\ *) printf '%s\n' "$status";;
        *) printf '%s\n' RECONCILE_REQUIRED;;
    esac
}
"""

_PREPARE_JOB = _PREPARE_COMMON + r"""
exec 9>"$state/job.lock"
flock -n 9 || exit 1
[ "$(cat "$state/status")" = PENDING ] || exit 1
write_state RUNNING
scratch=
result=FAILED
finish() {
    code=$?
    trap - EXIT
    if [ -n "$scratch" ]; then rm -rf -- "$scratch"; fi
    if [ "$code" -ne 0 ]; then write_state "$result"; fi
    exit "$code"
}
trap finish EXIT
clean_baseline
scratch=$(mktemp -d "$state/download.XXXXXXXX")
cd "$scratch"
base=https://raw.githubusercontent.com/gly-efhc/efhc/1591c34516128f9dbbcbe8a5578bfee15fa9fc0d/scripts/release
for name in install_server.sh runtime.sh managed.sh; do
    if command -v curl >/dev/null 2>&1; then
        curl --disable --fail --silent --show-error --proto '=https' \
            --connect-timeout 10 --max-time 60 --max-filesize 65536 \
            "$base/$name" --output "$name"
    else
        /usr/bin/python3 -I - "$base/$name" "$name" <<'PY'
import pathlib
import sys
import urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=15) as response:
    if response.geturl() != sys.argv[1]:
        raise ValueError("unexpected URL")
    data = response.read(65537)
    if len(data) > 65536:
        raise ValueError("oversize download")
    pathlib.Path(sys.argv[2]).write_bytes(data)
PY
    fi
done
sha256sum -c --strict <<'HASHES'
8b79ceac285b3ea5c48d54fffd2a4555ec8ee441f36b97a670d84b519051efae  install_server.sh
f6b5734531dd7b9cb45439685646c2b178fa621a56644d3d814e0e5253a2699a  runtime.sh
c451becd8fb2c88ad30d0a0caa31afddd015c140821e99c6905d1a282824164e  managed.sh
HASHES
clean_baseline
# Installation may partially modify packages; failure requires operator review.
result=RECONCILE_REQUIRED
env -i PATH="$PATH" LC_ALL=C HOME=/root DEBIAN_FRONTEND=noninteractive \
    /bin/bash "$scratch/install_server.sh"
docker_version=$(docker --version | awk '{gsub(/,/, "", $3); print $3}')
compose_version=$(docker compose version --short)
[[ "$docker_version" =~ ^[0-9][A-Za-z0-9.+-]{0,63}$ ]]
[[ "$compose_version" =~ ^v?[0-9][A-Za-z0-9.+-]{0,63}$ ]]
[ ! -e /opt/efhc/shared/backup.key ] && [ ! -L /opt/efhc/shared/backup.key ]
[ ! -e /opt/efhc/current ] && [ ! -L /opt/efhc/current ]
cd /
rm -rf -- "$scratch"
scratch=
write_state "SUCCEEDED $docker_version $compose_version"
"""

_PREPARE_START = _PREPARE_COMMON + r"""
# mkdir is the exclusive operation claim; an interrupted launch is never replayed.
if [ -e "$state" ] || [ -L "$state" ]; then
    read_state
    exit
fi
if ! clean_baseline; then
    printf '%s\n' RECONCILE_REQUIRED
    exit
fi
if ! mkdir -m 700 -- "$state"; then
    read_state
    exit
fi
write_state PENDING
if ! systemd-run --quiet --no-block --expand-environment=no --unit="$unit" \
    --property=Type=oneshot --property=RemainAfterExit=yes \
    --property=TimeoutStartSec=30min \
    --property=StandardOutput=null --property=StandardError=null \
    /bin/bash -c """ + shlex.quote(_PREPARE_JOB) + r""" >/dev/null 2>&1; then
    printf '%s\n' RECONCILE_REQUIRED
    exit
fi
printf '%s\n' PENDING
"""

BOOTSTRAP_PREPARE_COMMAND = "/bin/bash -c " + shlex.quote(_PREPARE_START)
BOOTSTRAP_PREPARE_STATUS_COMMAND = "/bin/bash -c " + shlex.quote(
    _PREPARE_COMMON + "\nread_state\n")


def validate_prepare_reply(raw: bytes) -> str:
    # The SSH output is never passed through to logs verbatim.
    try:
        status = raw.decode("ascii")
    except UnicodeError as exc:
        raise Invalid("invalid preparation status") from exc
    if status in {name + "\n" for name in (
            "NOT_STARTED", "PENDING", "RUNNING", "FAILED", "RECONCILE_REQUIRED")}:
        return status.strip()
    if re.fullmatch(r"SUCCEEDED [0-9][A-Za-z0-9.+-]{0,63} "
                    r"v?[0-9][A-Za-z0-9.+-]{0,63}\n", status, re.ASCII):
        return status.strip()
    raise Invalid("invalid preparation status")


def bootstrap_prepare(expected: str, host: str, host_pin: str,
                      mode: str) -> str:
    if not match(FINGERPRINT, expected) or not match(FINGERPRINT, host_pin) or "%" in host:
        raise Invalid("configuration invalid")
    commands = {"bootstrap-prepare": BOOTSTRAP_PREPARE_COMMAND,
                "bootstrap-prepare-status": BOOTSTRAP_PREPARE_STATUS_COMMAND}
    if mode not in commands:
        raise Invalid("configuration invalid")
    try:
        address = str(ipaddress.ip_address(host))
    except ValueError as exc:
        raise Invalid("configuration invalid") from exc
    try:
        with verified_bootstrap_identity(expected) as identity:
            candidate = scan_host_key(address)
            if candidate is None:
                return "BRIDGE_BOOTSTRAP_PREPARE_FAILED HOST_SCAN_UNAVAILABLE"
            observed, public = candidate
            if not hmac.compare_digest(observed, host_pin):
                return "BRIDGE_BOOTSTRAP_PREPARE_FAILED HOST_PIN_MISMATCH"
            with tempfile.NamedTemporaryFile(prefix="efhc-known-hosts-", mode="w+b") as known:
                os.fchmod(known.fileno(), 0o600)
                known.write(address.encode("ascii") + b" " + public)
                known.flush()
                argv = bootstrap_ssh_argv(address, identity, known.name)
                argv[-1] = commands[mode]
                reply = bootstrap_ssh_read(argv)
        return "BRIDGE_BOOTSTRAP_PREPARE_STATUS " + validate_prepare_reply(reply)
    except BootstrapKeyError as exc:
        return "BRIDGE_BOOTSTRAP_PREPARE_FAILED KEY_" + str(exc)
    except BootstrapSSHError as exc:
        return "BRIDGE_BOOTSTRAP_PREPARE_UNKNOWN " + str(exc)
    except Invalid:
        return "BRIDGE_BOOTSTRAP_PREPARE_UNKNOWN RESPONSE_INVALID"
    except OSError:
        return "BRIDGE_BOOTSTRAP_PREPARE_UNKNOWN TEMP_FILE_FAILED"


class PreflightHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "EFHC-Bridge/1"
    sys_version = ""

    def setup(self) -> None:
        self.request.settimeout(10.0)
        super().setup()

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def send_json(self, status: int, data: dict[str, Any]) -> None:
        body = encode(data)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        self.close_connection = True

    def send_error(self, code: int, message: str | None = None,
                   explain: str | None = None) -> None:
        self.send_json(code, {"error": "INVALID_HTTP_REQUEST"})

    def do_GET(self) -> None:
        if self.path == "/health":
            self.send_json(200, {"status": "ok"})
        else:
            self.send_json(404, {"error": "NOT_FOUND"})

    def do_POST(self) -> None:
        self.send_json(404, {"error": "NOT_FOUND"})


def main() -> None:
    port = int(os.environ.get("PORT", "10000"))
    if not 1 <= port <= 65535:
        raise Invalid("configuration invalid")
    mode = os.environ.get("BRIDGE_MODE", "normal")
    if mode == "normal":
        handler = make_handler(Config.from_env())
    elif mode == "preflight":
        host = os.environ.get("BRIDGE_SSH_HOST", "")
        result = ssh_banner_reachable(host)
        print("BRIDGE_PREFLIGHT_SSH_REACHABLE" if result else
              "BRIDGE_PREFLIGHT_SSH_UNREACHABLE", flush=True)
        handler = PreflightHandler
    elif mode == "bootstrap-check":
        scan = os.environ.get("BRIDGE_BOOTSTRAP_HOST_SCAN", "0")
        if scan not in {"0", "1"}:
            raise Invalid("configuration invalid")
        expected = os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", "")
        print(bootstrap_key_check(expected), flush=True)
        if scan == "1":
            observed = observed_host_fingerprint(os.environ.get("BRIDGE_SSH_HOST", ""))
            print("BRIDGE_BOOTSTRAP_HOST_ED25519_UNVERIFIED " + observed if observed else
                  "BRIDGE_BOOTSTRAP_HOST_ED25519_UNAVAILABLE", flush=True)
        handler = PreflightHandler
    elif mode == "bootstrap-diagnose":
        marker, inventory = bootstrap_diagnose(
            os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SSH_HOST", ""),
            os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""))
        print(marker + (" " + encode(inventory).decode("ascii") if inventory is not None else ""),
              flush=True)
        handler = PreflightHandler
    elif mode in {"build-prepare", "build-prepare-status"}:
        import sys
        from bridge.build_environment import build_environment
        print(build_environment(
            os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SSH_HOST", ""),
            os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
            mode, sys.modules[__name__]), flush=True)
        handler = PreflightHandler
    elif mode == "signed-artifact-transfer":
        import sys
        from bridge.signed_artifact_delivery import signed_artifact_transfer
        print(signed_artifact_transfer(
            sys.modules[__name__],
            os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SSH_HOST", ""),
            os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SIGNED_VERIFY_EXPECTED", "")), flush=True)
        handler = PreflightHandler
    elif mode in {"signed-verify", "signed-verify-status"}:
        import sys
        from bridge.signed_verify import signed_verify
        print(signed_verify(
            sys.modules[__name__],
            os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SSH_HOST", ""),
            os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SIGNED_VERIFY_EXPECTED", ""),
            "verify" if mode == "signed-verify" else "status"), flush=True)
        handler = PreflightHandler
    elif mode == "signer-status":
        import sys
        from bridge.artifact_signer import signer_status
        print(signer_status(
            sys.modules[__name__],
            os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SSH_HOST", ""),
            os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SIGNER_EXPECTED", "")), flush=True)
        handler = PreflightHandler
    elif mode == "signer-authorized":
        import sys
        from bridge.artifact_signer import authorized_sign
        print(authorized_sign(
            sys.modules[__name__],
            os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SSH_HOST", ""),
            os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SIGNER_EXPECTED", "")), flush=True)
        handler = PreflightHandler
    elif mode == "release-backup-attempt-diagnose-readonly":
        import sys
        from bridge.release_backup_attempt_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-backup-diagnose-readonly":
        import sys
        from bridge.release_backup_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-series-resource-diagnose-readonly":
        import sys
        from bridge.release_resource_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-ton-coverage-diagnose-readonly":
        import sys
        from bridge.release_ton_coverage_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-ton-coverage-0007-diagnose-readonly":
        import sys
        from bridge.release_ton_coverage_0007_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-ton-health-diagnose-readonly":
        import sys
        from bridge.release_ton_health_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-shop-wallet-proof-diagnose-readonly":
        import sys
        from bridge.release_shop_wallet_proof_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-update-post-diagnose-readonly":
        import sys
        from bridge.release_update_post_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode in {"release-recovery-native-reconcile-check-readonly", "release-recovery-native-reconcile-approved"}:
        import sys
        from bridge.release_native_reconcile import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
              os.environ.get("BRIDGE_RELEASE_RECONCILE_APPROVAL", ""),
              mode == "release-recovery-native-reconcile-approved")
        handler = PreflightHandler
    elif mode == "release-recovery-preflight-diagnose-readonly":
        import sys
        from bridge.release_recovery_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-build-diagnose-readonly":
        import sys
        from bridge.release_build_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-update-diagnose-readonly":
        import sys
        from bridge.release_update_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode in {"release-series-worker-diagnose-readonly", "release-series-0006-preflight-readonly"}:
        import sys
        from bridge.release_series_preflight import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
              worker_only=mode == "release-series-worker-diagnose-readonly")
        handler = PreflightHandler
    elif mode == "release-series-worker-post-diagnose-readonly":
        import sys
        from bridge.release_series_preflight import start
        from bridge.release_series_install import NEW_WORKER_SHA
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
              worker_only=True, expected_worker=NEW_WORKER_SHA)
        handler = PreflightHandler
    elif mode == "release-series-0006-worker-migrate-approved":
        import sys
        from bridge.release_series_install import migrate
        try:
            migrate(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
                    os.environ.get("BRIDGE_RELEASE_WORKER_APPROVAL", ""))
        except Exception:
            print("BRIDGE_SERIES_WORKER_MIGRATION_UNKNOWN_NO_RETRY", flush=True)
        handler = PreflightHandler
    elif mode == "release-series-0006-update-approved":
        import sys
        from bridge.release_series_install import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
              os.environ.get("BRIDGE_RELEASE_UPDATE_APPROVAL", ""))
        handler = PreflightHandler
    elif mode == "release-series-0007-preflight-readonly":
        import sys
        from bridge.release_series_0007 import preflight
        preflight(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode in {"release-series-0007-update-approved", "release-series-0007-status-readonly"}:
        import sys
        from bridge.release_series_0007 import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
              os.environ.get("BRIDGE_RELEASE_UPDATE_APPROVAL", ""),
              status_only=mode == "release-series-0007-status-readonly")
        handler = PreflightHandler
    elif mode in {"release-update-preflight", "release-update-approved"}:
        import sys
        from bridge.release_update_next import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
              apply=mode == "release-update-approved")
        handler = PreflightHandler
    elif mode in {"release-adsgram-csp-diagnose-readonly","release-adsgram-csp-patch-approved"}:
        import sys
        from bridge.release_adsgram_csp_0007 import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
              os.environ.get("BRIDGE_ADSGRAM_PATCH_APPROVAL", ""),
              os.environ.get("BRIDGE_ADSGRAM_PATCH_TEST_PROOF", ""),
              apply=mode == "release-adsgram-csp-patch-approved")
        handler = PreflightHandler
    elif mode in {"release-adsgram-sdk-build-approved", "release-adsgram-sdk-apply-approved", "release-adsgram-sdk-status-readonly"}:
        import sys
        from bridge.release_adsgram_sdk_0007 import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
              os.environ.get("BRIDGE_ADSGRAM_PATCH_APPROVAL", ""),
              os.environ.get("BRIDGE_ADSGRAM_SDK_TEST_PROOF", ""),
              mode={"release-adsgram-sdk-build-approved":"build","release-adsgram-sdk-apply-approved":"apply",
                    "release-adsgram-sdk-status-readonly":"status"}[mode])
        handler = PreflightHandler
    elif mode == "release-identity-counts-readonly":
        import sys
        from bridge.release_identity_counts import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode in {"release-adsgram-guard-build-approved", "release-adsgram-guard-apply-approved", "release-adsgram-guard-status-readonly"}:
        import sys
        from bridge.release_adsgram_guard_0007 import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
              os.environ.get("BRIDGE_ADSGRAM_GUARD_APPROVAL", ""),
              os.environ.get("BRIDGE_ADSGRAM_GUARD_TEST_PROOF", ""),
              mode={"release-adsgram-guard-build-approved":"build","release-adsgram-guard-apply-approved":"apply",
                    "release-adsgram-guard-status-readonly":"status"}[mode])
        handler = PreflightHandler
    elif mode in {"release-adsgram-media-build-approved", "release-adsgram-media-apply-approved", "release-adsgram-media-status-readonly"}:
        import sys
        from bridge.release_adsgram_media import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""),
              os.environ.get("BRIDGE_ADSGRAM_MEDIA_APPROVAL", ""),
              os.environ.get("BRIDGE_ADSGRAM_MEDIA_TEST_PROOF", ""),
              mode={"release-adsgram-media-build-approved":"build","release-adsgram-media-apply-approved":"apply",
                    "release-adsgram-media-status-readonly":"status"}[mode])
        handler = PreflightHandler
    elif mode == "release-adsgram-guard-preflight-readonly":
        import sys
        from bridge.release_adsgram_guard_preflight import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-adsgram-reward-preflight-readonly":
        import sys
        from bridge.release_adsgram_reward_preflight import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""))
        handler = PreflightHandler
    elif mode == "release-adsgram-media-attempt-diagnose-readonly":
        import sys
        from bridge.release_adsgram_attempt_diagnose import start
        start(sys.modules[__name__], os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", ""), media_current=True)
        handler = PreflightHandler
    elif mode in {"release-adsgram-attempt-diagnose-readonly", "release-adsgram-ton-diagnose-readonly"}:
        import sys
        from bridge.release_adsgram_attempt_diagnose import start
        raw = os.environ.get("BRIDGE_RELEASE_UPDATE_EXPECTED", "")
        start(sys.modules[__name__], raw)
        if mode == "release-adsgram-ton-diagnose-readonly":
            from bridge.release_ton_coverage_0007_diagnose import start as start_coverage
            start_coverage(sys.modules[__name__], raw)
        handler = PreflightHandler
    elif mode == "release-ads-task-diagnose-readonly":
        import sys
        from bridge.release_shop_gram_readonly import start
        start(sys.modules[__name__])
        handler = PreflightHandler
    elif mode == "release-data-audit-readonly":
        import sys
        from bridge.release_data_audit import start
        start(sys.modules[__name__])
        handler = PreflightHandler
    elif mode == "release-referral-forward-settings-approved":
        import sys
        from bridge.release_referral_settings import start
        start(sys.modules[__name__])
        handler = PreflightHandler
    elif mode == "release-referral-forward-repair-approved":
        import sys
        from bridge.release_referral_forward import start
        start(sys.modules[__name__])
        handler = PreflightHandler
    elif mode == "release-referral-root-repair-approved":
        import sys
        from bridge.release_referral_root import start
        start(sys.modules[__name__])
        handler = PreflightHandler
    elif mode == "release-auth-flags-reconcile-approved":
        import sys
        from bridge.release_auth_flags_reconcile import start
        start(sys.modules[__name__])
        handler = PreflightHandler
    elif mode == "release-auth-flags-diagnose":
        import sys
        from bridge.release_auth_diagnose import start
        start(sys.modules[__name__])
        handler = PreflightHandler
    elif mode == "release-auth-flags-approved":
        import sys
        from bridge.release_auth_flags import start
        start(sys.modules[__name__])
        handler = PreflightHandler
    elif mode == "release-webhook-schema-adapter-approved":
        import sys
        from bridge.release_webhook_schema_adapter import apply
        status = apply(sys.modules[__name__])
        print("BRIDGE_RELEASE_WEBHOOK_ADAPTER " + encode(status).decode("ascii"),
              flush=True)
        handler = PreflightHandler
    elif mode == "release-webhook-evidence":
        import sys
        from bridge.release_webhook_evidence import evidence
        status = evidence(sys.modules[__name__])
        print("BRIDGE_RELEASE_WEBHOOK_EVIDENCE " + encode(status).decode("ascii"),
              flush=True)
        handler = PreflightHandler
    elif mode == "release-webhook-reconcile":
        import sys
        from bridge.release_webhook_reconcile import diagnose
        status = diagnose(sys.modules[__name__])
        print("BRIDGE_RELEASE_WEBHOOK_RECONCILE " + encode(status).decode("ascii"),
              flush=True)
        handler = PreflightHandler
    elif mode == "release-apply-recovery-approved":
        import sys
        from bridge.release_apply_recovery import start
        try:
            start(sys.modules[__name__])
        except Exception:
            print("BRIDGE_RELEASE_RECOVERY_START_UNKNOWN_NO_RETRY", flush=True)
        handler = PreflightHandler
    elif mode == "release-apply-repair-generated-db":
        import sys
        from bridge.release_apply_repair import repair
        status = repair(sys.modules[__name__])
        print("BRIDGE_RELEASE_DB_REPAIR " + encode(status).decode("ascii"),
              flush=True)
        handler = PreflightHandler
    elif mode == "release-apply-diagnose":
        import sys
        from bridge.release_apply_diagnose import diagnose
        status = diagnose(sys.modules[__name__])
        print("BRIDGE_RELEASE_APPLY_DIAGNOSE " + encode(status).decode("ascii"),
              flush=True)
        handler = PreflightHandler
    elif mode == "release-apply-approved":
        import sys
        from bridge.release_apply import start
        try:
            start(sys.modules[__name__])
        except Exception:
            print("BRIDGE_RELEASE_APPLY_START_UNKNOWN_NO_RETRY", flush=True)
        handler = PreflightHandler
    elif mode == "release-setup-claim-status":
        import sys
        from bridge.release_setup_bootstrap import claim_status
        status = claim_status(sys.modules[__name__])
        print("BRIDGE_SETUP_CLAIM_STATUS " + encode(status).decode("ascii"),
              flush=True)
        handler = PreflightHandler
    elif mode == "release-setup-renewal-status":
        import sys
        from bridge.release_setup_bootstrap import renewal_status
        status = renewal_status(sys.modules[__name__])
        if not re.fullmatch(r"[A-Z_]{1,80}", status):
            status = "STATE_UNKNOWN"
        print("BRIDGE_SETUP_RENEWAL_STATUS " + status, flush=True)
        handler = PreflightHandler
    elif mode == "release-setup-status":
        import sys
        from bridge.release_setup_bootstrap import stage_status
        status = stage_status(sys.modules[__name__])
        if not re.fullmatch(r"[A-Z_]{1,80}", status):
            status = "STAGE_UNKNOWN"
        print("BRIDGE_SETUP_STATUS " + status, flush=True)
        handler = PreflightHandler
    elif mode == "release-setup":
        import sys
        from bridge.release_setup_bootstrap import initialize
        from bridge.release_setup_web import fixture_handler, loopback_probe
        expiry = int(os.environ["BRIDGE_SETUP_EXPIRES_AT"])
        try:
            owner = initialize(sys.modules[__name__], expiry,
                               os.environ["BRIDGE_SETUP_CODE_SHA256"])
        except Exception:
            raise Invalid("signed setup unavailable") from None
        if not loopback_probe(owner):
            raise Invalid("setup HTTP proof unavailable")
        print("BRIDGE_RELEASE_SETUP_LOOPBACK_PASS", flush=True)
        print("BRIDGE_RELEASE_SETUP_READY", flush=True)
        handler = fixture_handler(owner)
    elif mode == "signer-preflight":
        from bridge.signer_preflight import preflight
        print(preflight(), flush=True)
        handler = PreflightHandler
    elif mode == "artifact-receive":
        import sys
        from bridge.artifact_receive import (
            PinnedArtifactStore, make_artifact_handler, read_config)
        token_digest, expires_at = read_config()
        from bridge.signing_enrollment_worker import recipient_request
        public, fingerprint = recipient_request(encode({
            "public": os.environ["BRIDGE_SIGNING_RECIPIENT_PUBLIC_KEY"],
            "fingerprint": os.environ["BRIDGE_SIGNING_RECIPIENT_FINGERPRINT"],
        }))
        print("BRIDGE_BUILD_RECIPIENT_PUBLIC " + encode({
            "public": public, "fingerprint": fingerprint}).decode("ascii"), flush=True)
        store = PinnedArtifactStore(
            os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SSH_HOST", ""),
            os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
            sys.modules[__name__], token_digest, expires_at)
        handler = make_artifact_handler(
            PreflightHandler, token_digest, expires_at, store)
    elif mode == "library-receive-fixture":
        from bridge.backup_delivery import DeliveryUnavailable
        from bridge.library_transfer import receive_fixture
        try:
            receive_fixture(os.environ["BRIDGE_LIBRARY_DOWNLOAD_URL"])
            print("BRIDGE_LIBRARY_RECEIVE_FIXTURE_PASS", flush=True)
        except (DeliveryUnavailable, KeyError):
            print("BRIDGE_LIBRARY_RECEIVE_FIXTURE_FAILED", flush=True)
        handler = PreflightHandler
    elif mode == "library-transfer-fixture":
        from bridge.backup_delivery import DeliveryUnavailable
        from bridge.library_transfer import transfer_fixture
        try:
            transfer_fixture()
            print("BRIDGE_LIBRARY_TRANSFER_FIXTURE_PASS", flush=True)
        except DeliveryUnavailable:
            print("BRIDGE_LIBRARY_TRANSFER_FIXTURE_FAILED", flush=True)
        handler = PreflightHandler
    elif mode in {"signing-cms-create", "signing-cms-transfer"}:
        import sys
        from bridge.backup_delivery import DeliveryUnavailable
        from bridge.signing_enrollment import PinnedEnrollment
        from bridge.library_transfer import upload_configured
        try:
            transport = PinnedEnrollment(
                os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
                os.environ.get("BRIDGE_SSH_HOST", ""),
                os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
                sys.modules[__name__],
            )
            if mode == "signing-cms-create":
                payload = encode({
                    "public": os.environ["BRIDGE_SIGNING_RECIPIENT_PUBLIC_KEY"],
                    "fingerprint": os.environ["BRIDGE_SIGNING_RECIPIENT_FINGERPRINT"],
                })
                metadata, _ = transport.call("create-cms", int(time.time()) + 120, payload)
                print("BRIDGE_SIGNING_CMS_STATUS " +
                      encode(metadata).decode("ascii"), flush=True)
            else:
                metadata, ciphertext = transport.call("download", int(time.time()) + 120)
                if metadata.get("format") != "CMS" or metadata["status"] != "READY":
                    raise DeliveryUnavailable("transfer unavailable")
                upload_configured(ciphertext, "application/octet-stream")
                print("BRIDGE_SIGNING_CMS_TRANSFER_PASS " +
                      encode(metadata).decode("ascii"), flush=True)
        except (DeliveryUnavailable, KeyError):
            print("BRIDGE_SIGNING_CMS_RECONCILE_REQUIRED", flush=True)
        handler = PreflightHandler
    elif mode == "signing-enrollment-status":
        import sys
        from bridge.backup_delivery import DeliveryUnavailable
        from bridge.signing_enrollment import PinnedEnrollment
        try:
            transport = PinnedEnrollment(
                os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
                os.environ.get("BRIDGE_SSH_HOST", ""),
                os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
                sys.modules[__name__],
            )
            metadata, _ = transport.call("inspect", int(time.time()) + 120)
            print("BRIDGE_SIGNING_ENROLLMENT_STATUS " +
                  encode(metadata).decode("ascii"), flush=True)
        except DeliveryUnavailable:
            print("BRIDGE_SIGNING_ENROLLMENT_STATUS_UNAVAILABLE", flush=True)
        handler = PreflightHandler
    elif mode == "signing-enrollment":
        import sys
        from bridge.backup_delivery_transport import read_config
        from bridge.signing_enrollment import PinnedEnrollment, make_enrollment_handler
        enrollment_config = read_config()
        transport = PinnedEnrollment(
            os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SSH_HOST", ""),
            os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
            sys.modules[__name__],
        )
        handler = make_enrollment_handler(enrollment_config, transport)
    elif mode == "backup-delivery-fixture":
        import sys
        from bridge.backup_delivery import make_fixture_handler
        from bridge.backup_delivery_transport import PinnedFixtureClaim, read_config
        fixture_config = read_config()
        claim = PinnedFixtureClaim(
            os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SSH_HOST", ""),
            os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
            sys.modules[__name__],
        )
        handler = make_fixture_handler(fixture_config, claim)
    elif mode in {"bootstrap-prepare", "bootstrap-prepare-status"}:
        print(bootstrap_prepare(
            os.environ.get("BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT", ""),
            os.environ.get("BRIDGE_SSH_HOST", ""),
            os.environ.get("BRIDGE_BOOTSTRAP_HOST_FINGERPRINT", ""),
            mode), flush=True)
        handler = PreflightHandler
    else:
        raise Invalid("configuration invalid")
    # TLS is required at the trusted HTTPS ingress. Never expose this listener directly.
    class QuietHTTPServer(HTTPServer):
        def handle_error(self, _request: Any, _client_address: Any) -> None:
            # Exceptions from HTTP clients must not dump request data to process logs.
            return

    with QuietHTTPServer(("0.0.0.0", port), handler) as server:
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except (Invalid, ValueError, OSError):
        raise SystemExit("Bridge configuration or listener unavailable") from None
