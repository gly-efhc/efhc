"""Read-only, on-demand Linux cgroup resource observation for TEST."""
from __future__ import annotations

import asyncio
import math
import os
import time
from pathlib import Path
from typing import Any

_ROOT = Path("/sys/fs/cgroup")
_MAX = 2**63 - 1


def _read(path: Path) -> str:
    with path.open(encoding="ascii") as handle:
        value = handle.read(65537)
    if len(value) > 65536:
        raise ValueError("cgroup metric too large")
    return value.strip()


def _integer(value: str) -> int:
    number = int(value)
    if not 0 <= number <= _MAX:
        raise ValueError("invalid cgroup count")
    return number


def _limit(value: str) -> int | None:
    return None if value == "max" else _integer(value)


def _cpus(value: str) -> int:
    found: set[int] = set()
    for item in value.split(","):
        bounds = item.split("-")
        if len(bounds) not in {1, 2}:
            raise ValueError("invalid CPU set")
        first, last = int(bounds[0]), int(bounds[-1])
        if not 0 <= first <= last < 65536:
            raise ValueError("invalid CPU set")
        found.update(range(first, last + 1))
    return len(found)


def _usage(root: Path) -> int:
    fields = dict(line.split() for line in _read(
        root / "cpu.stat"
    ).splitlines())
    return _integer(fields["usage_usec"])


def _scope() -> Path:
    # Linux unified cgroup self-relative scope. Resolve only inside sysfs.
    lines = _read(Path("/proc/self/cgroup")).splitlines()
    items = [row[3:] for row in lines if row.startswith("0::")]
    if len(items) != 1 or not items[0].startswith("/"):
        raise ValueError("Unified cgroup hierarchy required")
    relative = items[0].lstrip("/")
    candidate = (_ROOT / relative).resolve(strict=True)
    if not candidate.is_relative_to(_ROOT):
        raise ValueError("invalid cgroup path")
    return candidate


def _effective_limit(root: Path, name: str) -> int | None:
    limits = []
    for directory in (root, *root.parents):
        if not directory.is_relative_to(_ROOT):
            break
        try:
            limit = _limit(_read(directory / name))
        except FileNotFoundError:
            if directory == _ROOT and directory != root:
                break
            raise
        if limit is not None:
            limits.append(limit)
        if directory == _ROOT:
            break
    return min(limits) if limits else None


def _memory(root: Path, stem: str) -> tuple[int, int, int] | None:
    capacity = _effective_limit(root, stem + ".max")
    if capacity is None or capacity <= 0:
        return None
    used = _integer(_read(root / (stem + ".current")))
    if used > capacity:
        # Changing limits or reclaim cannot justify fake free.
        return None
    return capacity, used, capacity - used


def _quota_cores(root: Path) -> float | None:
    try:
        cores = _cpus(_read(root / "cpuset.cpus.effective"))
    except (OSError, ValueError):
        # Affinity is a process fact, not a host CPU count fallback.
        cores = len(os.sched_getaffinity(0))
    limits: list[float] = [float(cores)]
    for directory in (root, *root.parents):
        if not directory.is_relative_to(_ROOT):
            break
        try:
            quota, period = _read(directory / "cpu.max").split()
        except FileNotFoundError:
            if directory == _ROOT and directory != root:
                break
            raise
        if quota != "max":
            limits.append(_integer(quota) / _integer(period))
        if directory == _ROOT:
            break
    result = min(limits)
    return result if result > 0 and math.isfinite(result) else None


def _memory_or_none(
    root: Path, stem: str,
) -> tuple[int, int, int] | None:
    try:
        return _memory(root, stem)
    except (OSError, ValueError, KeyError):
        return None


async def observe_test_container() -> dict[str, Any]:
    """Measure only this Render/cgroup, never host fallback."""
    data: dict[str, Any] = {}
    try:
        root = _scope()
    except (OSError, ValueError):
        return data
    try:
        cores = _quota_cores(root)
        if cores is not None:
            begin = time.monotonic()
            before = _usage(root)
            await asyncio.sleep(0.25)
            after = _usage(root)
            interval = time.monotonic() - begin
            if after >= before and interval > 0:
                data["cpu_cores"] = round(cores, 3)
                data["cpu_percent"] = round(
                    (after - before) / (interval * 10000 * cores), 1
                )
    except (OSError, ValueError, KeyError, ZeroDivisionError):
        pass
    for field, stem in (("ram", "memory"), ("swap", "memory.swap")):
        value = _memory_or_none(root, stem)
        if value is not None:
            total, used, available = value
            data[field] = {
                "total_bytes": str(total),
                "used_bytes": str(used),
                "available_bytes": str(available),
            }
    return data
