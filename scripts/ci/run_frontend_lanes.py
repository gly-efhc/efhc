"""Run the existing frontend source suite once, grouped by actual domain."""
import os
from pathlib import Path
import subprocess

root = Path(__file__).resolve().parents[2]
regression = root / "tests/frontend/regression"
common = [root / "tests/frontend/parity/contracts.test.mjs",
          regression / "telegram-sdk-bootstrap.test.mjs",
          regression / "telegram-viewport-resume.test.mjs"]
groups = {"SHOP_UI": [], "TON_UI": [], "PWA": []}
for path in sorted(regression.glob("current-*.test.mjs")):
    name = path.name
    if name.startswith("current-shop-"):
        groups["SHOP_UI"].append(path)
    elif name in ("current-official-tonconnect-runtime.test.mjs", "current-owner-mainnet-wallet-boundary.test.mjs"):
        # The dedicated TON workflow owns these two exact tests.
        continue
    elif name.startswith("current-tonconnect-"):
        groups["TON_UI"].append(path)
    elif name.startswith(("current-pwa-", "current-serwist-")):
        groups["PWA"].append(path)
    else:
        common.append(path)
selected = list(common)
for lane, paths in groups.items():
    if os.environ.get(lane) == "true":
        selected.extend(paths)
    print(f"{lane}: {len(paths)} tests files; selected={os.environ.get(lane) == 'true'}", flush=True)
if not selected or any(not path.is_file() for path in selected):
    raise SystemExit("Missing frontend regression input")
raise SystemExit(subprocess.call(["node", "--test", *map(str, selected)], cwd=root / "frontend"))
