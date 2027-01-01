#!/usr/bin/env python3
"""Temporary first-install commissioning UI; HTTPS or private SSH.

Only a trusted signed SFX launcher may invoke this wrapper. It never starts
the ordinary application until a single authenticated setup choice is made.
"""

import argparse
import fcntl
import contextlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import stat
import signal
import time


class SetupRequestPolicy:
    def __init__(self, port, token, domain=None):
        self.host = domain or f"127.0.0.1:{port}"
        self.origin = f"{'https' if domain else 'http'}://{self.host}"
        self.require_https = domain is not None
        self.token = token

    def transport(self, forwarded_proto):
        return not self.require_https or forwarded_proto == "https"

    def authorized(self, host, origin, token):
        return (
            host == self.host and origin == self.origin
            and isinstance(token, str)
            and hmac.compare_digest(token.encode(), self.token.encode())
        )

    @staticmethod
    def length(raw, encoding, limit):
        if (
            encoding is not None or not isinstance(raw, str)
            or not re.fullmatch(r"[0-9]{1,15}", raw)
        ):
            raise ValueError("invalid content length")
        size = int(raw)
        if not 0 < size <= limit:
            raise ValueError("upload limit exceeded")
        return size


PAGE = """<!doctype html><html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport"
 content="width=device-width,initial-scale=1">
<title>EFHC · Настройка сервера</title>
<style nonce="__NONCE__">
:root{color-scheme:dark;font:16px system-ui,sans-serif}
body{background:#0b0a10;color:#f5f3f0;margin:0;padding:18px}
main{max-width:550px;margin:24px auto}
section{border:1px solid #5b477e;border-radius:12px;padding:16px;
margin:16px 0}
label,input,button{display:block;width:100%;box-sizing:border-box}
input,button{background:#0b0a10;color:#f5f3f0;border:1px solid #5b477e;
border-radius:12px;padding:12px;margin:10px 0}
button{cursor:pointer;font:inherit}
input[type=checkbox]{display:inline;width:auto;margin-right:8px}
small{display:block;color:#c9c4d4;line-height:1.5}
#status{min-height:2em;white-space:pre-wrap}
</style></head><body><main><h2>EFHC · Настройка сервера</h2>
<section><label>Одноразовый код установки<input id="token"
 type="password" autocomplete="off"></label>
<small>Код выдаётся в защищённой консоли установки. Приложение ещё
не запущено.</small></section>
<section><button id="fresh">Начать с новой базой</button></section>
<section><label>Зашифрованная база данных<input id="archive"
 type="file" accept=".enc"></label>
<label>Ключ старой резервной копии<input id="key" type="file"></label>
<label><input id="fence" type="checkbox">Старый сервер остановлен.</label>
<button id="load">Загрузить базу данных</button>
<small>Настройки и ключ нового сервера сохраняются.
Архив должен быть создан в той же версии SFX. Если версии отличаются,
сначала установите совместимую версию; затем выполните обновление.</small></section>
<section id="status" role="status" aria-live="polite"></section>
<script nonce="__NONCE__">
const g = id => document.getElementById(id);
const send = async (path, body, type) => {
  const response = await fetch(path, {method:"POST", body,
    headers:{"X-EFHC-Setup":g("token").value, "Content-Type":type}});
  if (!response.ok) throw Error("Операция отклонена. Проверьте код и файлы.");
};
let busy = false;
async function finish(mode){
  if (busy) return;
  if (mode === "import" && (!g("fence").checked ||
      !g("archive").files[0] || !g("key").files[0])) {
    g("status").textContent = "Выберите оба файла и подтвердите остановку.";
    return;
  }
  busy = true; g("fresh").disabled = g("load").disabled = true;
  try {
    if (mode === "import") {
      g("status").textContent = "Загрузка архива…";
      await send("/upload/archive", g("archive").files[0],
        "application/octet-stream");
      g("status").textContent = "Загрузка ключа…";
      await send("/upload/key", g("key").files[0],
        "application/octet-stream");
    }
    await send("/commission", JSON.stringify({mode,
      source_stopped: mode === "import"}), "application/json");
    g("token").value = ""; g("archive").value = ""; g("key").value = "";
    g("status").textContent =
      "Запрос принят. Результат проверьте в защищённой консоли.";
  } catch (error) {
    g("status").textContent = error.message;
    busy = false; g("fresh").disabled = g("load").disabled = false;
  }
}
g("fresh").onclick = () => finish("fresh");
g("load").onclick = () => finish("import");
</script></main></body></html>"""


class SetupServer(HTTPServer):
    def __init__(self, port, token, directory, limit, deadline, domain=None):
        self.policy = SetupRequestPolicy(port, token, domain)
        self.directory = directory
        self.limit = limit
        self.deadline = deadline
        self.selection = None
        self.failed_auth = 0
        super().__init__(("127.0.0.1", port), SetupHandler)
        self.timeout = 1
        if port == 0 and domain is None:
            self.policy = SetupRequestPolicy(self.server_port, token)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(15)
        return connection, address


class SetupHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        # Do not retain filenames, tokens, key content or request metadata.
        pass

    def reply(self, status, body=b"", nonce=None):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        csp = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        if nonce:
            csp += (
                f"; script-src 'nonce-{nonce}';"
                f" style-src 'nonce-{nonce}'; connect-src 'self'"
            )
        self.send_header("Content-Security-Policy", csp)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.wfile.write(body)

    def do_GET(self):
        if (
            self.path != "/"
            or self.headers.get("Host") != self.server.policy.host
            or not self.server.policy.transport(self.headers.get("X-Forwarded-Proto"))
            or self.server.selection is not None
            or time.monotonic() >= self.server.deadline
        ):
            self.reply(404)
            return
        nonce = secrets.token_urlsafe(24)
        self.reply(200, PAGE.replace("__NONCE__", nonce).encode(), nonce)

    def _length(self, maximum):
        values = self.headers.get_all("Content-Length") or []
        if len(values) != 1:
            raise ValueError("ambiguous content length")
        return self.server.policy.length(
            values[0], self.headers.get("Transfer-Encoding"), maximum
        )

    def upload(self, name, maximum):
        if self.headers.get("Content-Type") != "application/octet-stream":
            raise ValueError("unsupported upload type")
        remaining = self._length(maximum)
        path = self.server.directory / name
        if path.exists():
            raise ValueError("upload already received")
        temporary = path.with_suffix(".part")
        try:
            with temporary.open("xb") as output:
                while remaining:
                    if time.monotonic() >= self.server.deadline:
                        raise ValueError("setup expired")
                    chunk = self.rfile.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ValueError("truncated upload")
                    output.write(chunk)
                    remaining -= len(chunk)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def choose(self):
        if self.headers.get("Content-Type") != "application/json":
            raise ValueError("unsupported request")
        data = json.loads(self.rfile.read(self._length(256)))
        if not isinstance(data, dict) or set(data) != {
            "mode", "source_stopped",
        }:
            raise ValueError("invalid choice")
        if data == {"mode": "fresh", "source_stopped": False}:
            self.server.selection = "fresh"
        elif (
            data["mode"] == "import" and data["source_stopped"] is True
            and (self.server.directory / "archive.enc").is_file()
            and (self.server.directory / "old.key").is_file()
        ):
            self.server.selection = "import"
        else:
            raise ValueError("missing archive/key or old server fence")

    def do_POST(self):
        if (
            self.server.selection is not None
            or self.server.failed_auth >= 5
            or time.monotonic() >= self.server.deadline
        ):
            self.reply(403)
            return
        if not self.server.policy.transport(self.headers.get("X-Forwarded-Proto")):
            self.reply(403)
            return
        if not self.server.policy.authorized(
            self.headers.get("Host"), self.headers.get("Origin"),
            self.headers.get("X-EFHC-Setup"),
        ):
            self.server.failed_auth += 1
            self.reply(403)
            return
        try:
            if self.path == "/upload/archive":
                self.upload("archive.enc", self.server.limit)
            elif self.path == "/upload/key":
                self.upload("old.key", 4096)
            elif self.path == "/commission":
                self.choose()
            else:
                self.reply(404)
                return
            self.reply(200)
        except (ValueError, OSError):
            self.reply(400)


def fresh_home(home):
    for path in (
        "current", "shared/release.env", "shared/compose-project",
        "shared/initial-import.json", "update.state",
    ):
        candidate = home / path
        if candidate.exists() or candidate.is_symlink():
            raise ValueError("existing managed deployment")
    for path in ("releases", "packages", "backups"):
        directory = home / path
        if directory.exists() and any(directory.iterdir()):
            raise ValueError("existing managed data")


DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]


def docker_output(*args):
    return subprocess.check_output(
        [*DOCKER, *args], text=True, stderr=subprocess.DEVNULL,
    ).strip()


def require_empty_project():
    project = os.getenv("COMPOSE_PROJECT_NAME") or "efhc"
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project):
        raise ValueError("invalid project")
    if docker_output("ps", "-aq", "--filter", "label=org.efhc.initial-setup"):
        raise ValueError("unfinished temporary setup requires operator review")
    label = f"label=com.docker.compose.project={project}"
    for resource in ("ps", "network", "volume"):
        args = ["ps", "-aq"] if resource == "ps" else [resource, "ls", "-q"]
        if docker_output(*args, "--filter", label):
            raise ValueError("existing project resources")
    for suffix in ("efhc_postgres_data", "efhc_caddy_data", "efhc_caddy_config"):
        volume = f"{project}_{suffix}"
        if docker_output("volume", "ls", "--format", "{{.Name}}").splitlines().count(volume):
            raise ValueError("existing named volume")


@contextlib.contextmanager
def commissioning_lock(home):
    fd = os.open(
        home / "update.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600,
    )
    try:
        info = os.fstat(fd)
        if info.st_uid != 0 or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode):
            raise ValueError("untrusted setup lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def https_settings(configuration):
    from deployment_preflight import bindings, validate
    if validate(Path(configuration)) != "production":
        raise ValueError("TLS commissioning requires production profile")
    values, invalid = bindings(Path(configuration))
    if invalid:
        raise ValueError("invalid configuration")
    domain, email = values["APP_DOMAIN"].lower(), values["ACME_EMAIL"]
    if (
        not re.fullmatch(r"[a-z0-9.-]{3,253}", domain)
        or not re.fullmatch(r"[A-Za-z0-9_.+@-]{3,254}", email)
    ):
        raise ValueError("invalid TLS bindings")
    return domain, email


@contextlib.contextmanager
def temporary_https(directory, domain, email, port):
    token = secrets.token_hex(16)
    name = f"efhc-initial-setup-{token}"
    label = "org.efhc.initial-setup"
    for part in ("caddy-data", "caddy-config"):
        (directory / part).mkdir(mode=0o700)
    caddyfile = directory / "Caddyfile"
    caddyfile.write_text(
        "{\n  admin off\n  email " + email + "\n}\n"
        + domain + " {\n  header X-EFHC-Commissioning " + token
        + "\n  reverse_proxy 127.0.0.1:"
        + str(port) + "\n}\n",
        encoding="ascii",
    )
    container = docker_output(
        "create", "--name", name, "--label", f"{label}={token}",
        "--network", "host", "--read-only",
        "--security-opt", "no-new-privileges:true",
        "--cap-drop", "ALL", "--cap-add", "NET_BIND_SERVICE",
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
        "--volume", f"{caddyfile}:/etc/caddy/Caddyfile:ro",
        "--volume", f"{directory / 'caddy-data'}:/data:rw",
        "--volume", f"{directory / 'caddy-config'}:/config:rw",
        "caddy:2-alpine",
    )
    if not re.fullmatch(r"[0-9a-f]{64}", container):
        raise ValueError("temporary Caddy identity unavailable")
    try:
        docker_output("start", container)
        yield token
    finally:
        actual = docker_output(
            "inspect", "--format",
            '{{index .Config.Labels "org.efhc.initial-setup"}}',
            container,
        )
        if actual != token:
            raise ValueError("temporary Caddy identity mismatch")
        docker_output("rm", "--force", container)


def wait_for_https(domain, proxy_identity):
    # Explicit local address proves the certificate is served by this
    # host, not the old server still present in DNS. Never disable CA
    # or hostname verification. No setup token is printed until success.
    checked = subprocess.run(
        ["curl", "--fail", "--silent", "--include", "--noproxy", "*",
         "--max-time", "8",
         "--retry", "25", "--retry-all-errors", "--retry-delay", "2",
         "--retry-max-time", "180", "--proto", "=https",
         "--resolve", f"{domain}:443:127.0.0.1", f"https://{domain}/"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=200, check=False,
    )
    expected = (rb"(?im)^x-efhc-commissioning: " + proxy_identity.encode() + rb"\r?$")
    if (checked.returncode or b"EFHC" not in checked.stdout
            or not re.search(expected, checked.stdout)):
        raise ValueError("public HTTPS setup is not available")


def await_setup(server, token, domain, port, console, proxy_identity):
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        if domain:
            wait_for_https(domain, proxy_identity)
            print(f"[EFHC] Open https://{domain}/", file=console, flush=True)
        else:
            print("[EFHC] Forward this port over private SSH only:", port, file=console)
        print("[EFHC] Temporary setup code:", token, file=console, flush=True)
        while (
            server.selection is None and server.failed_auth < 5
            and time.monotonic() < server.deadline
        ):
            time.sleep(0.2)
        return server.selection
    finally:
        server.shutdown()
        worker.join()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("checksum", type=Path)
    parser.add_argument("configuration", type=Path)
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--operator-console-fd", type=int)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--private-ssh-setup", action="store_true")
    modes.add_argument("--mobile-https-setup", action="store_true")
    args = parser.parse_args()
    if (
        os.geteuid() != 0 or not 1024 <= args.port <= 65535
        or (args.operator_console_fd is not None
            and args.operator_console_fd <= 2)
    ):
        raise SystemExit("[EFHC] Private setup requires local root.")
    home = Path(os.getenv("EFHC_RELEASE_HOME", "/opt/efhc"))
    try:
        if home.is_symlink() or not home.is_dir() or ":" in str(home):
            raise ValueError("host not prepared by signed installer")
        info = home.stat()
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("untrusted release home")
        files = [str(path.resolve(strict=True)) for path in (
            args.package, args.checksum, args.configuration,
        )]
        scripts = Path(__file__).resolve().parent
        # Never place the token in ordinary stdout/stderr installation
        # logs. A trusted launcher may supply a dedicated owner channel;
        # otherwise a real operator terminal is required.
        console = (
            open("/dev/tty", "w", encoding="utf-8")
            if args.operator_console_fd is None
            else os.fdopen(os.dup(args.operator_console_fd), "w")
        )
        with console, tempfile.TemporaryDirectory(dir=home) as directory:
            private = Path(directory)
            with commissioning_lock(home):
                fresh_home(home)
                require_empty_project()
                subprocess.run(
                    ["python3", str(scripts / "release_package.py"),
                     "verify", *files[:2]], check=True,
                )
                limit = min(shutil.disk_usage(home).free // 16, 64 * 2**30)
                if limit < 1024 * 1024:
                    raise ValueError("insufficient storage")
                token = secrets.token_urlsafe(32)
                deadline = time.monotonic() + 3600
                domain = None
                proxy = contextlib.nullcontext()
                if args.mobile_https_setup:
                    domain, email = https_settings(files[2])
                    proxy = temporary_https(private, domain, email, args.port)
                with SetupServer(
                    args.port, token, private, limit, deadline, domain,
                ) as server, proxy as proxy_identity:
                    selection = await_setup(
                        server, token, domain, args.port, console, proxy_identity,
                    )
                if selection is None:
                    raise ValueError("setup did not complete")
            # The temporary listener, Caddy and setup lock are gone before
            # the verified installer acquires its own managed release lock.
            command = ["bash", str(scripts / "install_release.sh"), *files]
            if selection == "import":
                command += [
                    "--import-db", str(private / "archive.enc"),
                    str(private / "old.key"),
                    "--confirm-source-stopped",
                ]
            subprocess.run(command, check=True)
    except (ValueError, OSError, subprocess.SubprocessError, KeyboardInterrupt):
        raise SystemExit(
            "[EFHC] Commissioning did not complete. Check the trusted console before retrying."
        ) from None


def interrupt(_signal, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    main()
