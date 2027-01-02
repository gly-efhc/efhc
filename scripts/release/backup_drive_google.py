"""Fixed-host Google REST adapter for dormant BackupDriveWorker.

All calls are initiated only by explicit worker actions after operator setup.
The default class has no constructor network effects; tests inject a transport.
No redirect, proxy, arbitrary destination, delete, trash, share or list-all API.
"""
from __future__ import annotations

import http.client
import json
import re
import ssl
from collections.abc import Callable
from typing import Any, BinaryIO
from urllib.parse import urlencode, urlsplit

from app.services.admin.backup_drive_worker import DriveError, OAuthClient

_TOKEN_HOST = "oauth2.googleapis.com"
_DRIVE_HOST = "www.googleapis.com"
_API = "/drive/v3"
_UPLOAD = "/upload/drive/v3/files"
_SCOPE = "https://www.googleapis.com/auth/drive.file"
_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_FIELDS = "id,name,mimeType,trashed,parents,size,sha256Checksum"
_FOLDER = "application/vnd.google-apps.folder"
_MAX_RESPONSE = 1024 * 1024
_UPLOAD_CHUNK = 4 * 1024 * 1024
Response = tuple[int, dict[str, str], bytes]
Transport = Callable[[str, str, str, dict[str, str], bytes | None], Response]


def _https(host: str, method: str, path: str, headers: dict[str, str],
           body: bytes | None) -> Response:
    if host not in {_TOKEN_HOST, _DRIVE_HOST} or not path.startswith("/") or path.startswith("//"):
        raise DriveError("DRIVE_DESTINATION_REJECTED")
    connection = http.client.HTTPSConnection(host, timeout=30, context=ssl.create_default_context())
    try:
        connection.request(method, path, body=body, headers=headers)
        result = connection.getresponse()
        content = result.read(_MAX_RESPONSE + 1)
        if len(content) > _MAX_RESPONSE:
            raise DriveError("DRIVE_RESPONSE_INVALID")
        return result.status, {key.lower(): value for key, value in result.getheaders()}, content
    except (OSError, http.client.HTTPException):
        raise DriveError("DRIVE_RETRY_REQUIRED") from None
    finally:
        connection.close()


def _json(body: bytes) -> dict[str, Any]:
    try:
        result = json.loads(body)
    except (ValueError, UnicodeError):
        raise DriveError("DRIVE_RESPONSE_INVALID") from None
    if not isinstance(result, dict):
        raise DriveError("DRIVE_RESPONSE_INVALID")
    return result


def _error(status: int, body: bytes) -> DriveError:
    try:
        value = _json(body)
        entry = value.get("error")
        if entry == "invalid_grant":
            return DriveError("DRIVE_REAUTHORIZE_REQUIRED")
        if isinstance(entry, dict):
            errors = entry.get("errors", [])
            if isinstance(errors, list) and any(
                isinstance(item, dict) and item.get("reason") == "storageQuotaExceeded"
                for item in errors
            ):
                return DriveError("DRIVE_QUOTA_FULL")
    except DriveError:
        pass
    if status == 401:
        return DriveError("DRIVE_REAUTHORIZE_REQUIRED")
    if status == 429 or status >= 500:
        return DriveError("DRIVE_RETRY_REQUIRED")
    return DriveError("DRIVE_PROVIDER_REJECTED")


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise DriveError("DRIVE_RESPONSE_INVALID")
    return value


class GoogleDriveProvider:
    def __init__(self, transport: Transport = _https):
        self.request = transport

    def _token(self, fields: dict[str, str], prior: str | None = None) -> tuple[str, str]:
        status, _, body = self.request(_TOKEN_HOST, "POST", "/token", {
            "Content-Type": "application/x-www-form-urlencoded",
        }, urlencode(fields).encode("ascii"))
        if status != 200:
            raise _error(status, body)
        value = _json(body)
        access, refresh = value.get("access_token"), value.get("refresh_token", prior)
        if (not isinstance(access, str) or not access or len(access) > 8192
                or not isinstance(refresh, str) or not refresh or len(refresh) > 8192
                or str(value.get("token_type", "")).lower() != "bearer"
                or (value.get("scope") is not None and value["scope"] != _SCOPE)):
            raise DriveError("DRIVE_TOKEN_RESPONSE_INVALID")
        return access, refresh

    def exchange(self, client: OAuthClient, code: str, verifier: str) -> tuple[str, str]:
        return self._token({"client_id": client.client_id, "client_secret": client.client_secret,
                            "code": code, "code_verifier": verifier,
                            "redirect_uri": client.redirect_uri, "grant_type": "authorization_code"})

    def refresh(self, client: OAuthClient, refresh: str) -> tuple[str, str]:
        return self._token({"client_id": client.client_id, "client_secret": client.client_secret,
                            "refresh_token": refresh, "grant_type": "refresh_token"}, refresh)

    def revoke(self, refresh: str) -> None:
        status, _, body = self.request(_TOKEN_HOST, "POST", "/revoke", {
            "Content-Type": "application/x-www-form-urlencoded",
        }, urlencode({"token": refresh}).encode("ascii"))
        if status == 200:
            return
        if status == 400 and _json(body).get("error") == "invalid_token":
            return  # Already revoked/expired.
        raise _error(status, body)

    @staticmethod
    def _headers(access: str) -> dict[str, str]:
        if not access or len(access) > 8192 or any(ord(c) < 33 or ord(c) > 126 for c in access):
            raise DriveError("DRIVE_TOKEN_RESPONSE_INVALID")
        return {"Authorization": "Bearer " + access, "Accept": "application/json"}

    def _call(self, access: str, method: str, path: str, *, data: dict[str, Any] | None = None,
              allowed: tuple[int, ...] = (200,)) -> tuple[int, dict[str, Any]]:
        headers = self._headers(access)
        body = None
        if data is not None:
            body = json.dumps(data, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
        status, _, raw = self.request(_DRIVE_HOST, method, path, headers, body)
        if status not in allowed:
            raise _error(status, raw)
        return status, _json(raw) if status != 404 else {}

    def account(self, access: str) -> dict[str, str]:
        _, value = self._call(access, "GET", _API + "/about?" + urlencode({
            "fields": "user(permissionId,emailAddress),storageQuota(limit,usage)",
        }))
        account = value.get("user")
        if not isinstance(account, dict):
            raise DriveError("DRIVE_ACCOUNT_UNPROVEN")
        email = account.get("emailAddress")
        if not isinstance(email, str) or not 1 <= len(email) <= 320 or "@" not in email:
            raise DriveError("DRIVE_ACCOUNT_UNPROVEN")
        result = {"email": email, "permission_id": _identifier(account.get("permissionId"))}
        quota = value.get("storageQuota", {})
        if isinstance(quota, dict):
            for key, public in (("limit", "quota_limit_bytes"), ("usage", "quota_used_bytes")):
                number = quota.get(key)
                if isinstance(number, str) and re.fullmatch(r"[0-9]{1,30}", number):
                    result[public] = number
        return result

    def new_id(self, access: str) -> str:
        _, value = self._call(access, "GET", _API + "/files/generateIds?" + urlencode({
            "count": "1", "space": "drive", "type": "files",
        }))
        ids = value.get("ids")
        if not isinstance(ids, list) or len(ids) != 1:
            raise DriveError("DRIVE_RESPONSE_INVALID")
        return _identifier(ids[0])

    def _file(self, access: str, file_id: str) -> dict[str, Any] | None:
        status, value = self._call(access, "GET", _API + "/files/" + _identifier(file_id) +
                                   "?" + urlencode({"fields": _FIELDS}), allowed=(200, 404))
        return value if status == 200 else None

    def _owner_only(self, access: str, file_id: str, account: dict[str, str]) -> None:
        _, value = self._call(access, "GET", _API + "/files/" + _identifier(file_id) +
                              "/permissions?" + urlencode({"fields": "nextPageToken,permissions(id,type,role)"}))
        permissions = value.get("permissions")
        if (value.get("nextPageToken") or not isinstance(permissions, list)
                or len(permissions) != 1 or permissions[0] != {
                    "id": account["permission_id"], "type": "user", "role": "owner",
                }):
            raise DriveError("DRIVE_FOLDER_NOT_PRIVATE")

    def ensure_folder(self, access: str, file_id: str, account: dict[str, str]) -> None:
        current = self._file(access, file_id)
        if current is None:
            headers = self._headers(access)
            headers["Content-Type"] = "application/json"
            status, _, raw = self.request(_DRIVE_HOST, "POST", _API + "/files?" + urlencode({
                "fields": _FIELDS,
            }), headers, json.dumps({"id": file_id, "name": "EFHC encrypted backups",
                                    "mimeType": _FOLDER}).encode("utf-8"))
            if status not in {200, 201, 409}:
                raise _error(status, raw)
            current = self._file(access, file_id)
        if (current is None or current.get("id") != file_id or current.get("mimeType") != _FOLDER
                or current.get("trashed") is not False or current.get("name") != "EFHC encrypted backups"):
            raise DriveError("DRIVE_FOLDER_UNPROVEN")
        self._owner_only(access, file_id, account)

    def _verified_file(self, access: str, current: dict[str, Any], file_id: str,
                       folder: str, account: dict[str, str], name: str,
                       size: int, checksum: str) -> None:
        if (current.get("id") != file_id or current.get("name") != name
                or current.get("mimeType") != "application/octet-stream"
                or current.get("trashed") is not False or current.get("parents") != [folder]
                or current.get("size") != str(size) or current.get("sha256Checksum") != checksum):
            raise DriveError("DRIVE_ARTIFACT_UNPROVEN")
        self._owner_only(access, file_id, account)

    def ensure_file(self, access: str, file_id: str, folder: str, account: dict[str, str],
                    name: str, stream: BinaryIO, size: int, checksum: str) -> None:
        _identifier(file_id)
        _identifier(folder)
        current = self._file(access, file_id)
        if current is not None:
            self._verified_file(access, current, file_id, folder, account, name, size, checksum)
            return
        headers = self._headers(access)
        headers.update({"Content-Type": "application/json",
                        "X-Upload-Content-Type": "application/octet-stream",
                        "X-Upload-Content-Length": str(size)})
        status, response, raw = self.request(_DRIVE_HOST, "POST", _UPLOAD + "?" + urlencode({
            "uploadType": "resumable", "fields": _FIELDS,
        }), headers, json.dumps({"id": file_id, "name": name, "parents": [folder],
                                "mimeType": "application/octet-stream"}).encode("utf-8"))
        if status == 409:
            current = self._file(access, file_id)
            if current is None:
                raise DriveError("DRIVE_RETRY_REQUIRED")
            self._verified_file(access, current, file_id, folder, account, name, size, checksum)
            return
        if status not in {200, 201}:
            raise _error(status, raw)
        location = urlsplit(response.get("location", ""))
        if (location.scheme != "https" or location.netloc != _DRIVE_HOST
                or location.path != _UPLOAD or not location.query or location.fragment
                or len(location.query) > 16384):
            raise DriveError("DRIVE_DESTINATION_REJECTED")
        path = location.path + "?" + location.query
        stream.seek(0)
        offset = 0
        while offset < size:
            chunk = stream.read(min(_UPLOAD_CHUNK, size - offset))
            if not chunk or len(chunk) > size - offset:
                raise DriveError("DRIVE_ARTIFACT_INVALID")
            end = offset + len(chunk) - 1
            headers = self._headers(access)
            headers.update({"Content-Type": "application/octet-stream",
                            "Content-Length": str(len(chunk)),
                            "Content-Range": f"bytes {offset}-{end}/{size}"})
            status, response, raw = self.request(_DRIVE_HOST, "PUT", path, headers, chunk)
            if end + 1 == size:
                if status not in {200, 201}:
                    raise _error(status, raw)
            elif status != 308 or response.get("range") != f"bytes=0-{end}":
                raise DriveError("DRIVE_RETRY_REQUIRED")
            offset = end + 1
        current = self._file(access, file_id)
        if current is None:
            raise DriveError("DRIVE_ARTIFACT_UNPROVEN")
        self._verified_file(access, current, file_id, folder, account, name, size, checksum)
