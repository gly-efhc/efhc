"""Fixed, bounded one-time EFHC BUILD preparation; never runs RELEASE."""
from __future__ import annotations

import hmac
import ipaddress
import os
import re
import shlex
import tempfile

ROOT = "/var/lib/efhc-build"
STATE = "/var/lib/efhc-build-prepare-v1"
PUBLIC_SHA = "1591c34516128f9dbbcbe8a5578bfee15fa9fc0d"
PUBLIC_TREE = "82f0d6eedac5cdf4aece991182616d9b8453e803"

STATE_READ = r"""set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
state=/var/lib/efhc-build-prepare-v1
if [ ! -e "$state" ] && [ ! -L "$state" ]; then printf 'NOT_STARTED\n'; exit 0; fi
if [ ! -d "$state" ] || [ -L "$state" ] ||
   [ "$(stat -c '%u:%a' "$state")" != 0:700 ] ||
   [ ! -f "$state/status" ] || [ -L "$state/status" ] ||
   [ "$(stat -c '%u:%a' "$state/status")" != 0:600 ] ||
   [ "$(stat -c '%s' "$state/status")" -gt 128 ]; then
    printf 'RECONCILE_REQUIRED\n'; exit 0
fi
status="$(cat -- "$state/status")"
case "$status" in
    PENDING|RUNNING)
        case "$(systemctl show efhc-build-prepare-v1.service -p ActiveState --value 2>/dev/null || true)" in
            activating|active) printf '%s\n' "$status";;
            *) printf 'RECONCILE_REQUIRED\n';;
        esac;;
    *) printf '%s\n' "$status";;
esac
"""

PUBLIC_PREFLIGHT = r"""set -euo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export HOME=/var/lib/efhc-build/workspace/home
export GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0
test "$(id -un)" = efhc-build
test "$(id -nG)" = efhc-build
test ! -r /run/docker.sock
test "$(makeself --version)" = "Makeself version 2.5.0"
test -w /var/lib/efhc-build/workspace/source
test -w /var/lib/efhc-build/workspace/artifacts
cd /var/lib/efhc-build/workspace/source
git init --quiet
if ! timeout 90 git -c credential.helper= fetch --quiet --depth=1         https://github.com/gly-efhc/efhc.git @PUBLIC_SHA@; then
    printf 'PUBLIC_UNAVAILABLE\n'
    exit 0
fi
git checkout --quiet --detach FETCH_HEAD
test "$(git rev-parse HEAD)" = @PUBLIC_SHA@
test "$(git rev-parse HEAD^{tree})" = @PUBLIC_TREE@
test -z "$(git status --porcelain --untracked-files=all)"
printf 'PUBLIC_READY\n'
""".replace("@PUBLIC_SHA@", PUBLIC_SHA).replace("@PUBLIC_TREE@", PUBLIC_TREE)

WORKER = r"""set -Eeuo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export DEBIAN_FRONTEND=noninteractive
state=/var/lib/efhc-build-prepare-v1
root=/var/lib/efhc-build
workspace="$root/workspace"
exec > "$state/setup.log" 2>&1
mark() { printf '%s\n' "$1" > "$state/status.new"; mv -T "$state/status.new" "$state/status"; }
trap 'mark FAILED' ERR
mark RUNNING
test ! -e "$root" && test ! -L "$root"
if getent passwd efhc-build >/dev/null || getent group efhc-build >/dev/null; then false; fi
test ! -e /etc/systemd/system/efhc-build.slice
available="$(df -B1 --output=avail /var/lib | tail -1 | tr -d ' ')"
test "$available" -ge 42949672960
packages=()
if command -v makeself >/dev/null; then
    test "$(makeself --version)" = "Makeself version 2.5.0"
else
    packages+=(makeself=2.5.0-1)
fi
command -v git >/dev/null || packages+=(git)
command -v python3 >/dev/null || packages+=(python3)
command -v gpg >/dev/null || packages+=(gnupg)
command -v gpgv >/dev/null || packages+=(gpgv)
command -v mkfs.ext4 >/dev/null || packages+=(e2fsprogs)
if (( ${#packages[@]} )); then
    apt-get -o DPkg::Lock::Timeout=30 update -qq
    apt-get -o DPkg::Lock::Timeout=30 install -y --no-upgrade --no-install-recommends "${packages[@]}"
fi
for command in git python3 gpg gpgv tar gzip sha256sum mkfs.ext4 systemd-run; do
    command -v "$command" >/dev/null
done
test "$(makeself --version)" = "Makeself version 2.5.0"
install -d -m 711 "$root"
install -d -m 755 "$workspace"
fallocate -l 24G "$root/storage.img"
chmod 600 "$root/storage.img"
mkfs.ext4 -q -m 0 -F -E nodiscard "$root/storage.img"
test "$(( $(stat -c %b "$root/storage.img") * 512 ))" -ge 25769803776
mount_unit="$(systemd-escape --path --suffix=mount "$workspace")"
test ! -e "/etc/systemd/system/$mount_unit"
cat > "/etc/systemd/system/$mount_unit" <<'UNIT'
[Unit]
Description=EFHC BUILD bounded workspace
[Mount]
What=/var/lib/efhc-build/storage.img
Where=/var/lib/efhc-build/workspace
Type=ext4
Options=loop,nodev,nosuid,nodiscard
[Install]
WantedBy=multi-user.target
UNIT
chmod 644 "/etc/systemd/system/$mount_unit"
cat > /etc/systemd/system/efhc-build.slice <<'UNIT'
[Unit]
Description=EFHC isolated build resource limits
[Slice]
CPUQuota=200%
MemoryHigh=2G
MemoryMax=3G
TasksMax=256
IOWeight=50
UNIT
chmod 644 /etc/systemd/system/efhc-build.slice
systemctl daemon-reload
systemctl enable --now "$mount_unit"
mountpoint -q "$workspace"
test "$(stat -c '%s' "$root/storage.img")" = 25769803776
useradd --system --user-group --no-create-home --home-dir "$workspace/home"     --shell /usr/sbin/nologin efhc-build
passwd -l efhc-build
for name in home source artifacts; do
    install -d -m 700 -o efhc-build -g efhc-build "$workspace/$name"
done
test "$(id -nG efhc-build)" = efhc-build
test "$(getent passwd efhc-build | cut -d: -f7)" = /usr/sbin/nologin
output="$(systemd-run --quiet --wait --pipe --collect --expand-environment=no     --unit=efhc-build-public-preflight-v1 --slice=efhc-build.slice     -p User=efhc-build -p Group=efhc-build -p NoNewPrivileges=yes     -p ProtectSystem=strict -p ProtectHome=yes -p PrivateTmp=yes     -p PrivateDevices=yes -p CapabilityBoundingSet= -p RestrictSUIDSGID=yes     -p 'ReadWritePaths=/var/lib/efhc-build/workspace'     -p 'InaccessiblePaths=-/run/docker.sock -/opt/efhc -/var/lib/efhc-signing-enrollment'     -p RuntimeMaxSec=120 -p LimitFSIZE=2G     /bin/bash -c @PUBLIC_PREFLIGHT@)"
case "$output" in PUBLIC_READY|PUBLIC_UNAVAILABLE) ;; *) false ;; esac
capacity="$(df -B1 --output=size "$workspace" | tail -1 | tr -d ' ')"
test "$capacity" -gt 20000000000
test "$capacity" -le 25769803776
test "$(systemctl show -p MemoryMax --value efhc-build.slice)" = 3221225472
test "$(systemctl show -p TasksMax --value efhc-build.slice)" = 256
test "$(systemctl show -p CPUQuotaPerSecUSec --value efhc-build.slice)" = 2s
mark "READY 2.5.0 $capacity $output"
""".replace("@PUBLIC_PREFLIGHT@", shlex.quote(PUBLIC_PREFLIGHT))

START = r"""set -eu
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
state=/var/lib/efhc-build-prepare-v1
if [ -e "$state" ] || [ -L "$state" ]; then
    @STATE_READ@
    exit 0
fi
if [ -e /var/lib/efhc-build ] || [ -L /var/lib/efhc-build ] || getent passwd efhc-build >/dev/null ||
    getent group efhc-build >/dev/null || [ -e /etc/systemd/system/efhc-build.slice ]; then
    printf 'RECONCILE_REQUIRED\n'; exit 0
fi
if ! mkdir -m 700 "$state"; then printf 'RECONCILE_REQUIRED\n'; exit 0; fi
printf 'PENDING\n' > "$state/status"
if ! systemd-run --quiet --no-block --collect --expand-environment=no --unit=efhc-build-prepare-v1        -p RuntimeMaxSec=420 /bin/bash -c @WORKER@; then
    printf 'FAILED\n' > "$state/status"
fi
printf 'PENDING\n'
""".replace("@STATE_READ@", STATE_READ).replace("@WORKER@", shlex.quote(WORKER))


def validate(raw):
    try:
        value = raw.decode("ascii")
    except UnicodeError as exc:
        raise ValueError("invalid status") from exc
    if value in {name + "\n" for name in (
            "NOT_STARTED", "PENDING", "RUNNING", "FAILED", "RECONCILE_REQUIRED")}:
        return value.strip()
    match = re.fullmatch(r"READY 2\.5\.0 ([0-9]{11}) (PUBLIC_READY|PUBLIC_UNAVAILABLE)\n",
                         value, re.ASCII)
    if not match or not 20000000000 < int(match[1]) <= 25769803776:
        raise ValueError("invalid status")
    return value.strip()


def build_environment(expected, host, host_pin, mode, control):
    if (not control.match(control.FINGERPRINT, expected)
            or not control.match(control.FINGERPRINT, host_pin) or "%" in host):
        raise control.Invalid("configuration invalid")
    command = {"build-prepare": START, "build-prepare-status": STATE_READ}.get(mode)
    if command is None:
        raise control.Invalid("configuration invalid")
    try:
        host = str(ipaddress.ip_address(host))
        with control.verified_bootstrap_identity(expected) as identity:
            candidate = control.scan_host_key(host)
            if candidate is None or not hmac.compare_digest(candidate[0], host_pin):
                return "BRIDGE_BUILD_PREPARE_FAILED HOST_PIN"
            with tempfile.NamedTemporaryFile(prefix="efhc-known-hosts-", mode="w+b") as known:
                os.fchmod(known.fileno(), 0o600)
                known.write(host.encode("ascii") + b" " + candidate[1])
                known.flush()
                argv = control.bootstrap_ssh_argv(host, identity, known.name)
                argv[-1] = "/bin/bash -c " + shlex.quote(command)
                reply = control.bootstrap_ssh_read(argv)
        return "BRIDGE_BUILD_PREPARE_STATUS " + validate(reply)
    except (ValueError, OSError, control.BootstrapKeyError, control.BootstrapSSHError):
        return "BRIDGE_BUILD_PREPARE_RECONCILE_REQUIRED"
