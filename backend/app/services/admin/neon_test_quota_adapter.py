"""Optional verified TEST Neon branch quota; never physical SSD."""
from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx

from app.schemas.admin.admin_storage_status_schemas import (
    AdminStorageQuotaOut,
)

# Exact currently authorized Genesis TEST scope, also pinned by
# demo_backend.config. No credentials or numeric quota in source.
_PROJECT = "noisy-lake-52210282"
_BRANCH = "br-dawn-hill-bj0y46s0"
_HOST = "ep-proud-queen-bjqoiox6.c-3.eu-west-2.aws.neon.tech"
_HOSTS = frozenset({_HOST, _HOST.replace(".", "-pooler.", 1)})
NEON_MANAGEMENT_API_VERSION = 2
_API = f"https://console.neon.tech/api/v{NEON_MANAGEMENT_API_VERSION}"
QUOTA_KEY = "scheduler.storage.neon.test_quota"
_MAX_BYTES = 2**63 - 1
_MAX_AGE = timedelta(hours=1, minutes=5)


def configured_key() -> str | None:
    """Explicit optional TEST scope; never infer from provider name."""
    if (
        os.getenv("EFHC_TEST_NEON_QUOTA_ENABLED") != "1"
        or os.getenv("EFHC_DEMO_ENABLED", "").lower()
        not in {"1", "true", "yes", "on"}
        or os.getenv("DEMO_DATASET") != "genesis"
        or os.getenv("ENV") != "local"
        or os.getenv("ALLOW_REAL_FUNDS") != "false"
        or os.getenv("EFHC_TEST_NEON_PROJECT_ID") != _PROJECT
        or os.getenv("EFHC_TEST_NEON_BRANCH_ID") != _BRANCH
    ):
        return None
    try:
        host = urlsplit(os.getenv("DATABASE_URL", "")).hostname
        demo = urlsplit(os.getenv("DEMO_DATABASE_URL", "")).hostname
    except ValueError:
        return None
    if host not in _HOSTS or demo != host:
        return None
    key = os.getenv("EFHC_TEST_NEON_API_KEY", "").strip()
    return key or None


def _quota(
    limit: object, logical: object, *, moment: datetime,
) -> AdminStorageQuotaOut | None:
    if (
        type(limit) is not int or not 0 < limit <= _MAX_BYTES
        or type(logical) is not int or not 0 <= logical <= _MAX_BYTES
    ):
        return None
    return AdminStorageQuotaOut(
        source="neon_branch_quota", observed_at=moment,
        limit_bytes=str(limit), logical_size_bytes=str(logical),
        available_bytes=str(max(0, limit - logical)),
    )


def parse_provider_quota(
    project: object, branch: object, *, moment: datetime,
) -> AdminStorageQuotaOut | None:
    if not isinstance(project, dict) or not isinstance(branch, dict):
        return None
    p = project.get("project")
    b = branch.get("branch")
    if (
        not isinstance(p, dict) or not isinstance(b, dict)
        or p.get("id") != _PROJECT or b.get("id") != _BRANCH
        or b.get("project_id") != _PROJECT
    ):
        return None
    return _quota(
        p.get("branch_logical_size_limit_bytes"),
        b.get("logical_size"), moment=moment,
    )


async def fetch_quota(key: str) -> AdminStorageQuotaOut | None:
    # Fixed HTTPS origin; no redirects or user-supplied URL.
    # Fail closed without logging credentials, response body or headers.
    try:
        async with httpx.AsyncClient(
            timeout=5.0, follow_redirects=False,
            headers={"Authorization": f"Bearer {key}"},
        ) as client:
            project = await client.get(f"{_API}/projects/{_PROJECT}")
            project.raise_for_status()
            branch = await client.get(
                f"{_API}/projects/{_PROJECT}/branches/{_BRANCH}"
            )
            branch.raise_for_status()
            return parse_provider_quota(
                project.json(), branch.json(), moment=datetime.now(UTC),
            )
    except (httpx.HTTPError, ValueError):
        return None


def read_cached_quota(
    raw: str, *, now: datetime,
) -> AdminStorageQuotaOut | None:
    if not raw:
        return None
    try:
        sample = AdminStorageQuotaOut.model_validate_json(raw)
        if (
            sample.observed_at.utcoffset() != timedelta(0)
            or sample.observed_at > now
            or now - sample.observed_at > _MAX_AGE
        ):
            return None
        rebuilt = _quota(
            int(sample.limit_bytes), int(sample.logical_size_bytes),
            moment=sample.observed_at,
        )
        return sample if sample == rebuilt else None
    except (ValueError, TypeError, OverflowError):
        return None
