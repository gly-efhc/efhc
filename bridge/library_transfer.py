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
