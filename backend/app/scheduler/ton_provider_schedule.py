"""Absolute UTC phase arithmetic for Q1071 (no scheduler lifecycle)."""
from __future__ import annotations

from typing import Literal

Provider = Literal["tonapi", "toncenter"]
PERIOD_SEC = 1200
PHASE_SEC: dict[Provider, int] = {"tonapi": 0, "toncenter": 600}


def latest_due_slot(provider: Provider, now_epoch_sec: int) -> int | None:
    """Latest scheduled UTC epoch second; never derive from completion time.

    Caller owns persistent claim/progress and coalesces missed slots.
    This function does not claim a slot or assert that it completed.
    """
    phase = PHASE_SEC[provider]
    if now_epoch_sec < 0:
        raise ValueError("UTC epoch seconds must be nonnegative")
    if now_epoch_sec < phase:
        return None
    return phase + ((now_epoch_sec - phase) // PERIOD_SEC) * PERIOD_SEC
