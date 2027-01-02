"""Explicit signed-managed PostgreSQL protected HUB identity repair."""
from __future__ import annotations

import argparse
import os

from app.release.initial_data import reconcile_protected_hub_links


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", required=True)
    parser.parse_args()
    # Same managed or isolated restore-drill PostgreSQL boundary as
    # release additive migrations. Never target external Neon.
    if os.getenv("POSTGRES_HOST", "db") != "db":
        raise RuntimeError("RELEASE_PRIVATE_POSTGRES_REQUIRED")
    print(reconcile_protected_hub_links())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
