"""Single-purpose encrypted-file transport to an authorized Library PUT."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from bridge.backup_delivery import FIXTURE, DeliveryUnavailable

HEADER_NAMES = {"Content-Type", "x-ms-blob-content-type",
                "x-ms-blob-type", "x-ms-version"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def put_bytes(payload, mime, url, headers):
    try:
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname
                or not parsed.hostname.endswith(".oaiusercontent.com")
                or parsed.username or parsed.password or parsed.fragment
                or parsed.port not in (None, 443) or not parsed.query
                or not parsed.path or set(headers) != HEADER_NAMES
                or headers["Content-Type"] != mime
                or headers["x-ms-blob-content-type"] != mime
                or headers["x-ms-blob-type"] != "BlockBlob"
                or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
                                    headers["x-ms-version"])
                or not 0 < len(payload) <= 131072):
            raise DeliveryUnavailable("transfer unavailable")
        request = urllib.request.Request(url, data=payload, headers=headers,
                                         method="PUT")
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(request, timeout=30) as response:
            if response.status not in (200, 201):
                raise DeliveryUnavailable("transfer unavailable")
    except (OSError, ValueError, TypeError, urllib.error.URLError) as exc:
        # Never render the capability URL, headers or response body.
        raise DeliveryUnavailable("transfer unavailable") from exc


def upload_configured(payload, mime):
    try:
        url = os.environ["BRIDGE_LIBRARY_UPLOAD_URL"]
        headers = json.loads(os.environ["BRIDGE_LIBRARY_UPLOAD_HEADERS"])
        if not isinstance(headers, dict):
            raise ValueError()
        put_bytes(payload, mime, url, headers)
    except (KeyError, ValueError, TypeError) as exc:
        raise DeliveryUnavailable("transfer unavailable") from exc


def transfer_fixture():
    upload_configured(FIXTURE, "text/plain")


def receive_fixture(url):
    """Read exactly the approved harmless Library fixture; no disk or SSH."""
    try:
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != "https" or parsed.netloc != "chatgpt.com"
                or parsed.query or parsed.fragment
                or not re.fullmatch(
                    r"/backend-api/estuary/public_content/enc/[A-Za-z0-9._~%+=-]+",
                    parsed.path)):
            raise DeliveryUnavailable("transfer unavailable")
        request = urllib.request.Request(url, method="GET")
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(request, timeout=20) as response:
            if response.status != 200 or response.read(len(FIXTURE) + 1) != FIXTURE:
                raise DeliveryUnavailable("transfer unavailable")
    except (OSError, ValueError, TypeError, urllib.error.URLError) as exc:
        raise DeliveryUnavailable("transfer unavailable") from exc


def put_stream(source, size, mime, url, headers):
    """One exact bounded file PUT; never emit the capability URL or content."""
    try:
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname
                or not parsed.hostname.endswith(".oaiusercontent.com")
                or parsed.username or parsed.password or parsed.fragment
                or parsed.port not in (None, 443) or not parsed.query
                or not parsed.path or set(headers) != HEADER_NAMES
                or headers["Content-Type"] != mime
                or headers["x-ms-blob-content-type"] != mime
                or headers["x-ms-blob-type"] != "BlockBlob"
                or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", headers["x-ms-version"])
                or type(size) is not int or not 0 < size <= 128 * 1024 * 1024
                or os.fstat(source.fileno()).st_size != size or source.tell() != 0):
            raise DeliveryUnavailable("transfer unavailable")
        request_headers = dict(headers)
        request_headers["Content-Length"] = str(size)
        request = urllib.request.Request(url, data=source, headers=request_headers, method="PUT")
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(request, timeout=120) as response:
            if response.status not in (200, 201):
                raise DeliveryUnavailable("transfer unavailable")
    except (OSError, ValueError, TypeError, urllib.error.URLError) as exc:
        raise DeliveryUnavailable("transfer unavailable") from exc
