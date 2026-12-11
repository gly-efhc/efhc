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
)
ISOLATED_FILES = {
    "frontend/src/pages/referrals.tsx",
    "frontend/src/queries/useReferrals.ts",
    "frontend/src/services/referrals.service.ts",
}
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
