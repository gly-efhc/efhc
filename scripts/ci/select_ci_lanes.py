"""Select CI lanes from exact Git changes; unknown/shared changes fail broad."""
import json
import os
import subprocess

BACKEND_LANES = ("Backend", "Shop", "Identity", "Financial", "TON", "Scheduler", "TEST adapter")
FLAGS = ("frontend", "shop_ui", "ton_ui", "pwa")
# Explicit private route/feature boundaries; shared layout, CSS, auth, data,
# wallet, API, configuration and unknown files deliberately do not match.
ISOLATED_FRONTEND = (
    "frontend/src/pages/referrals/",
    "frontend/src/components/referrals/",
    "frontend/src/components/faq/",
    "frontend/src/hooks/faq/",
    "frontend/src/data/faq/",
)
ISOLATED_FILES = {
    "frontend/src/pages/referrals.tsx",
    "frontend/src/queries/useReferrals.ts",
    "frontend/src/services/referrals.service.ts",
    "frontend/src/components/dashboard/ReferralsDashboardRuntime.tsx",
    "frontend/src/pages/faq.tsx",
    "frontend/src/pages/ranks.tsx",
    "frontend/src/pages/support.tsx",
    "frontend/src/pages/tasks.tsx",
    "frontend/src/pages/ads.tsx",
}
# These test-only paths are already covered by the exact dedicated commands.
# Product code and shared fixtures remain broad until their dependency edges
# are established, so a test-only edit does not start unrelated database jobs.
DEDICATED_TEST_FILES = {
    "tests/integration/test_auth_runtime_postgresql.py": "Identity",
    "tests/integration/test_identity_resolver_postgresql.py": "Identity",
    "tests/integration/test_telegram_auth_session_postgresql.py": "Identity",
    "tests/integration/test_ton_auth_session_postgresql.py": "Identity",
    "tests/integration/test_exact_efhc_d8_postgresql.py": "Financial",
    "tests/integration/test_global_owner_financial_services_postgresql.py": "Financial",
    "tests/integration/test_financial_execution_barrier_postgresql.py": "Financial",
    "tests/integration/test_shop_transaction_ownership_postgresql.py": "Financial",
    "tests/integration/test_request_protection_postgresql.py": "Financial",
    "tests/integration/test_telegram_webhook_transaction_postgresql.py": "Financial",
    "tests/backend/unit/test_finance_spend_rules.py": "Financial",
    "tests/backend/panels/test_panel_protective_rules.py": "Financial",
    "tests/backend/watcher/test_ton_sdk_transport_candidate.py": "TON",
    "tests/integration/test_ton_provider_progress_postgresql.py": "TON",
    "tests/integration/test_shop_prepayment_postgresql.py": "Shop",
    "tests/integration/test_shop_signed_lifecycle.py": "Shop",
}
DEDICATED_TEST_PREFIXES = (
    ("tests/backend/identity/", "Identity"),
    ("tests/backend/scheduler/", "Scheduler"),
    ("tests/backend/test_adapter/", "TEST adapter"),
    ("tests/backend/shop/test_shop_prepayment", "Shop"),
)


def dedicated_test_lane(path):
    # conftest and helper edits can alter unrelated tests; do not classify them
    # as a single lane just because they live under a domain directory.
    if not path.rsplit("/", 1)[-1].startswith("test_") or not path.endswith(".py"):
        return None
    return DEDICATED_TEST_FILES.get(path) or next(
        (lane for prefix, lane in DEDICATED_TEST_PREFIXES if path.startswith(prefix)), None
    )


MANUAL = {
    "full": (FLAGS, BACKEND_LANES),
    "frontend": (("frontend",), ()),
    "backend": ((), BACKEND_LANES),
    "adapter": ((), ("TEST adapter",)),
    "ton": (("frontend", "ton_ui"), ("TON",)),
    "finance": ((), ("Financial",)),
    "identity": ((), ("Identity",)),
    "scheduler": ((), ("Scheduler",)),
    "shop": (("frontend", "shop_ui"), ("Shop", "Financial")),
    "pwa": (("frontend", "pwa"), ()),
}


def select_paths(paths):
    flags, lanes = set(), set()
    for path in paths:
        if path in ISOLATED_FILES or path.startswith(ISOLATED_FRONTEND):
            flags.add("frontend")
        elif path.startswith("tests/frontend/"):
            # Tests may define mixed contracts: run all frontend source lanes.
            # The rendered shop fixture itself is outside this directory.
            flags.update(("frontend", "ton_ui", "pwa"))
            if "shop" in path.lower():
                flags.add("shop_ui")
        elif path.startswith(("frontend/", "deployment/pages-tools/", "scripts/frontend/", "scripts/parity/")):
            flags.update(FLAGS)
        elif dedicated_test_lane(path) is not None:
            lanes.add(dedicated_test_lane(path))
        elif path.startswith(("backend/", "tests/backend/", "tests/integration/", "environments/test/")):
            # Backend dependency graph remains conservative: a changed server
            # contract may affect money, identity and the adapter. Do not narrow
            # production backend coverage by file-name guesses.
            lanes.update(BACKEND_LANES)
            if path.startswith(("environments/test/", "backend/openapi/", "backend/app/routes/", "backend/app/schemas/", "backend/app/contracts/", "backend/app/identity/", "backend/app/middleware/", "backend/app/core/", "backend/app/services/", "backend/app/domain/")) or path in {"backend/app/deps.py", "backend/app/main.py", "backend/app/database.py"}:
                flags.update(FLAGS)
        else:
            # Shared/unknown workflow, contract, script, dependency, or
            # configuration changes must qualify all possible consumers.
            flags.update(FLAGS)
            lanes.update(BACKEND_LANES)
    if not paths:
        flags.update(FLAGS)
        lanes.update(BACKEND_LANES)
    return flags, lanes


def outputs(flags, lanes, selected):
    result = {key: str(key in flags).lower() for key in FLAGS}
    result["backend_matrix"] = json.dumps([lane for lane in BACKEND_LANES if lane in lanes], separators=(",", ":"))
    result["selected"] = selected
    return result


def main():
    event = os.environ["EVENT"]
    if event == "workflow_dispatch":
        requested = os.environ.get("REQUESTED", "")
        if requested not in MANUAL:
            raise SystemExit("Invalid qualification scope")
        flags, lanes = MANUAL[requested]
        selected = requested
    else:
        selected = "auto"
        try:
            base = os.environ.get("BASE", "")
            if not base or not base.strip("0"):
                raise ValueError("No previous revision")
            if event == "pull_request":
                base = subprocess.check_output(["git", "merge-base", base, "HEAD"], text=True).strip()
            changed = subprocess.check_output(["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD"]).decode().split("\0")
            flags, lanes = select_paths([path for path in changed if path])
        except (ValueError, UnicodeError, subprocess.CalledProcessError):
            flags, lanes = FLAGS, BACKEND_LANES
    result = outputs(flags, lanes, selected)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for key, value in result.items():
            print(f"{key}={value}", file=out)
    print(result)


if __name__ == "__main__":
    main()
