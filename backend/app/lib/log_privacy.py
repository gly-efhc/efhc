(
    'Safe text redaction shared by technical and authentication '
    'diagnostics.'
)

from __future__ import annotations

import re
from collections.abc import Iterable

_URL_QUERY_RE = re.compile(r"(https?://[^\s?\"'<>#]+)[?#][^\s\"'<>]+")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_HEADER_RE = re.compile(
    r"(?im)\b(authorization|cookie|set-cookie|x-telegram-init-data)\s*:\s*[^\r\n]+"
)


def sensitive_assignment_pattern(
    fields: Iterable[str],
) -> re.Pattern[str]:
    aliases = "|".join(
        re.escape(key)
        for key in sorted(set(fields), key=len, reverse=True)
    )
    return re.compile(
        rf"(?i)(?<![\w-])([\"']?(?:{aliases})[\"']?\s*[=:]\s*)"
        r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;&]+)"
    )


def redact_sensitive_text(
    value: str, *, pattern: re.Pattern[str], mask: str
) -> str:
    (
        'Mask complete headers, bearer credentials, and '
        'quoted/unquoted assignments.'
    )
    value = _URL_QUERY_RE.sub(
        lambda match: f"{match.group(1)}?{mask}", value
    )
    value = _HEADER_RE.sub(
        lambda match: f"{match.group(1)}: {mask}", value
    )
    value = _BEARER_RE.sub(f"Bearer {mask}", value)
    return pattern.sub(lambda match: f"{match.group(1)}{mask}", value)
