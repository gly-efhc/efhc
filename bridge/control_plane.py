"""Small authenticated Bridge control plane. No network is used by its tests."""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import re
import selectors
import socket
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable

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
VERSION = re.compile(r"[0-9]{1,12}\.[0-9]{1,12}", re.ASCII)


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
                       "observed_release_sha", "observed_version", "health_ok", "error_code"}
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


def bootstrap_key_check(expected: str) -> str:
    if not match(FINGERPRINT, expected):
        raise Invalid("configuration invalid")

    def unavailable(reason: str) -> str:
        return "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE " + reason

    # Read only the two documented locations of this specific native secret.
    # Fall back only on absence, never on an unreadable or invalid primary.
    for path in (BOOTSTRAP_SECRET, BOOTSTRAP_NATIVE_SECRET):
        try:
            source = path.open("rb")
        except FileNotFoundError:
            continue
        except IsADirectoryError:
            return unavailable("NOT_REGULAR")
        except OSError:
            return unavailable("FILE_READ_FAILED")
        try:
            with source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    return unavailable("NOT_REGULAR")
                raw = source.read(MAX_BOOTSTRAP_KEY + 1)
        except OSError:
            return unavailable("FILE_READ_FAILED")
        break
    else:
        return unavailable("FILE_MISSING")

    if not raw:
        return unavailable("EMPTY")
    if len(raw) > MAX_BOOTSTRAP_KEY:
        return unavailable("TOO_LARGE")
    # Normalize only the private temporary copy, not the mounted secret.
    raw = raw.replace(b"\r\n", b"\n")
    if b"\r" in raw:
        return unavailable("FORMAT_UNKNOWN")
    raw = raw if raw.endswith(b"\n") else raw + b"\n"
    first = raw.partition(b"\n")[0]
    if (first.startswith((b"ssh-rsa ", b"ssh-ed25519 ", b"ssh-dss ",
                          b"ecdsa-sha2-", b"sk-")) or
            first in {b"-----BEGIN PUBLIC KEY-----", b"-----BEGIN RSA PUBLIC KEY-----",
                      b"---- BEGIN SSH2 PUBLIC KEY ----"}):
        return unavailable("FORMAT_PUBLIC")
    if first == b"-----BEGIN ENCRYPTED PRIVATE KEY-----":
        return unavailable("INTERRUPTED_OR_ENCRYPTED")
    if first.startswith(b"PuTTY-User-Key-File-"):
        return unavailable("FORMAT_UNSUPPORTED")
    private_armor = {
        b"-----BEGIN OPENSSH PRIVATE KEY-----": b"-----END OPENSSH PRIVATE KEY-----",
        b"-----BEGIN RSA PRIVATE KEY-----": b"-----END RSA PRIVATE KEY-----",
        b"-----BEGIN EC PRIVATE KEY-----": b"-----END EC PRIVATE KEY-----",
        b"-----BEGIN DSA PRIVATE KEY-----": b"-----END DSA PRIVATE KEY-----",
        b"-----BEGIN PRIVATE KEY-----": b"-----END PRIVATE KEY-----",
    }
    footer = private_armor.get(first)
    if footer is None:
        return unavailable("FORMAT_UNKNOWN")
    lines = raw.rstrip(b"\n").split(b"\n")
    if len(lines) < 3 or lines[-1] != footer:
        return unavailable("FORMAT_INCOMPLETE")

    try:
        with tempfile.NamedTemporaryFile(prefix="efhc-bootstrap-", mode="w+b") as target:
            # NamedTemporaryFile is exclusive; enforce owner-only permissions explicitly.
            os.fchmod(target.fileno(), 0o600)
            target.write(raw)
            target.flush()
            try:
                result = subprocess.run(["/usr/bin/ssh-keygen", "-y", "-P", "",
                                         "-f", target.name], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        timeout=5, check=True, env=KEY_COMMAND_ENV)
            except subprocess.TimeoutExpired:
                return unavailable("INTERRUPTED_OR_ENCRYPTED")
            except FileNotFoundError:
                return unavailable("KEYGEN_TOOL_MISSING")
            except (OSError, ValueError, subprocess.SubprocessError):
                return unavailable("KEYGEN_FAILED")
            try:
                observed = public_fingerprint(result.stdout)
            except (OSError, ValueError, subprocess.SubprocessError):
                return unavailable("FINGERPRINT_FAILED")
    except OSError:
        return unavailable("TEMP_COPY_FAILED")
    if observed is None:
        return unavailable("FINGERPRINT_FAILED")
    if hmac.compare_digest(observed, expected):
        return "BRIDGE_BOOTSTRAP_KEY_MATCH"
    return "BRIDGE_BOOTSTRAP_KEY_MISMATCH"

def observed_host_fingerprint(host: str) -> str | None:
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
        return public_fingerprint((" ".join(fields[1:]) + "\n").encode("ascii"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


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
