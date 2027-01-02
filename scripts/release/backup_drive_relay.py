"""Fixed root-only Unix transport to the isolated Drive worker."""
from __future__ import annotations

import http.client
import json
import socket

_SOCKET = "/run/efhc-drive/worker.sock"
_COMMANDS = frozenset({"status", "start", "callback", "confirm", "disconnect", "wake"})
_MAX = 16384


class DriveRelayError(RuntimeError):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


class _Local(http.client.HTTPConnection):
    def __init__(self, timeout: int = 90):
        super().__init__("efhc-drive", timeout=timeout)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(_SOCKET)


def request_worker(command: str, body: dict) -> dict:
    if command not in _COMMANDS or not isinstance(body, dict):
        raise DriveRelayError(400, "DRIVE_REQUEST_INVALID")
    encoded = json.dumps(body, separators=(",", ":")).encode("utf-8")
    if len(encoded) > _MAX:
        raise DriveRelayError(400, "DRIVE_REQUEST_INVALID")
    client = _Local(2 if command == "wake" else 90)
    try:
        client.request("POST", "/" + command, body=encoded,
                       headers={"Content-Type": "application/json"})
        response = client.getresponse()
        raw = response.read(_MAX + 1)
        if len(raw) > _MAX:
            raise DriveRelayError(503, "DRIVE_WORKER_UNAVAILABLE")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise DriveRelayError(503, "DRIVE_WORKER_UNAVAILABLE")
        if response.status != 200:
            code = data.get("error_code")
            if not isinstance(code, str) or not code.startswith("DRIVE_") or len(code) > 80:
                code = "DRIVE_WORKER_UNAVAILABLE"
            raise DriveRelayError(response.status if response.status in {400, 409, 503} else 503, code)
        return data
    except (OSError, ValueError, http.client.HTTPException):
        raise DriveRelayError(503, "DRIVE_WORKER_UNAVAILABLE") from None
    finally:
        client.close()
