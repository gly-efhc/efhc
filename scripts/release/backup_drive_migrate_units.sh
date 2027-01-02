#!/usr/bin/env bash
# Exact signed active-version setup only. Keep canonical base units and timer.
set -euo pipefail
umask 077
[[ ${EUID} -eq 0 && $# -eq 1 && "$1" == --confirm-drive-spool ]] || exit 2
script_dir="$(cd -- "$(dirname -- "$0")" && pwd -P)"
[[ "$script_dir" == "$(realpath -e /opt/efhc/current/scripts/release)" ]] || exit 2
source_drop="$script_dir/systemd/efhc-drive-spool.conf"
expected_drop=ce3b603678f9ee2c90b16e563964db004c03cfdf580eca30cf458053f076b025
marker=/run/efhc-storage/.drive-reload
units=(efhc-backup.service efhc-backup-broker.service)
declare -A old_sha=(
  [efhc-backup.service]=286bd1b5a7683918466d88d6fb1c523cf520a040ff7d693e7d8b6b37fa6cbdff
  [efhc-backup-broker.service]=dd82b93ffef88a78eb7723b258c9ba95b59d564ceac0d6ffbe956a9c96376425
)
created=()
claimed_marker=''
broker_reloaded=0
original_broker_id=''
root_file() {
  [[ -f "$1" && ! -L "$1" && -O "$1" ]] || return 1
  local mode
  mode="$(stat -c '%a' -- "$1")"
  (( (8#$mode & 8#022) == 0 ))
}
digest() { sha256sum -- "$1" | cut -d' ' -f1; }
pid_identity() {
  local pid
  pid="$(systemctl show -p MainPID --value efhc-backup-broker.service)"
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
  /usr/bin/python3 -c 'import sys; from pathlib import Path; p=sys.argv[1]; print(p+":"+Path("/proc/"+p+"/stat").read_text().rsplit(")",1)[1].split()[19])' "$pid"
}
release_marker() {
  if [[ -n "$claimed_marker" && -f "$marker" && ! -L "$marker" && -O "$marker" && "$(cat -- "$marker")" == "$claimed_marker" ]]; then
    rm -- "$marker"
  fi
  claimed_marker=''
}
idle_reload() {
  local previous current attempt
  systemctl is-active --quiet efhc-backup-broker.service || return 1
  previous="$(pid_identity)" || return 1
  [[ ! -e "$marker" && ! -L "$marker" ]] || return 1
  (set -o noclobber; printf '%s\n' "$previous" > "$marker") || return 1
  claimed_marker="$previous"
  for ((attempt=0;attempt<120;attempt++)); do
    if systemctl is-active --quiet efhc-backup-broker.service; then
      current="$(pid_identity 2>/dev/null || true)"
      if [[ -n "$current" && "$current" != "$previous" ]]; then
        broker_reloaded=1
        release_marker
        return 0
      fi
    fi
    sleep 1
  done
  release_marker
  return 1
}
rollback() {
  local code=$?
  trap - EXIT
  release_marker
  if (( code != 0 )); then
    local target
    for target in "${created[@]}"; do
      if root_file "$target" && [[ "$(digest "$target")" == "$expected_drop" ]]; then
        rm -- "$target"
      else
        printf '[EFHC] Drive unit rollback requires operator reconciliation.\n' >&2
      fi
    done
    if (( ${#created[@]} > 0 )); then
      systemctl daemon-reload || true
      current_broker_id="$(pid_identity 2>/dev/null || true)"
      if (( broker_reloaded )) || [[ "$current_broker_id" != "$original_broker_id" ]]; then
        if ! idle_reload; then
          printf '[EFHC] Drive unit rollback requires idle broker reconciliation.\n' >&2
        fi
      fi
    fi
    printf '[EFHC] Drive spool access not enabled; canonical backup units preserved.\n' >&2
  fi
  exit "$code"
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

root_file "$source_drop" && [[ "$(digest "$source_drop")" == "$expected_drop" ]] ||
  { echo 'Active signed Drive drop-in digest mismatch.' >&2; exit 1; }
[[ -d /run/efhc-storage && ! -L /run/efhc-storage && -O /run/efhc-storage ]] || exit 1
mode="$(stat -c '%a' -- /run/efhc-storage)"
(( (8#$mode & 8#022) == 0 )) || exit 1
original_broker_id="$(pid_identity)" || exit 1
for unit in "${units[@]}"; do
  base="/etc/systemd/system/$unit"
  source="$script_dir/systemd/$unit"
  directory="$base.d"
  target="$directory/efhc-drive-spool.conf"
  root_file "$base" && root_file "$source" &&
    [[ "$(digest "$base")" == "${old_sha[$unit]}" && "$(digest "$source")" == "${old_sha[$unit]}" ]] ||
    { echo 'Canonical backup base unit drift; operator review required.' >&2; exit 1; }
  [[ "$(systemctl show -p FragmentPath --value "$unit")" == "$base" ]] || exit 1
  current_drop="$(systemctl show -p DropInPaths --value "$unit")"
  [[ -z "$current_drop" || "$current_drop" == "$target" ]] || exit 1
  if [[ -e "$directory" || -L "$directory" ]]; then
    [[ -d "$directory" && ! -L "$directory" && -O "$directory" ]] || exit 1
    mode="$(stat -c '%a' -- "$directory")"
    (( (8#$mode & 8#022) == 0 )) || exit 1
    [[ -z "$(find "$directory" -mindepth 1 -maxdepth 1 ! -name efhc-drive-spool.conf -print -quit)" ]] || exit 1
  fi
  if [[ -e "$target" || -L "$target" ]]; then
    root_file "$target" && [[ "$(digest "$target")" == "$expected_drop" ]] || exit 1
  fi
done
# Only after both existing units pass, add the exact signed optional drop-ins.
for unit in "${units[@]}"; do
  directory="/etc/systemd/system/$unit.d"
  target="$directory/efhc-drive-spool.conf"
  if [[ ! -e "$target" ]]; then
    [[ -d "$directory" ]] || install -d -m 755 -o root -g root "$directory"
    temporary="$(mktemp "$directory/.drive-spool.XXXXXXXX")"
    install -m 644 -o root -g root -- "$source_drop" "$temporary"
    created+=("$target")
    mv -- "$temporary" "$target"
  fi
done
systemctl daemon-reload
systemd-analyze verify /etc/systemd/system/efhc-backup.service /etc/systemd/system/efhc-backup-broker.service
for unit in "${units[@]}"; do
  [[ "$(systemctl show -p DropInPaths --value "$unit")" == "/etc/systemd/system/$unit.d/efhc-drive-spool.conf" ]] || exit 1
  write_paths="$(systemctl show -p ReadWritePaths --value "$unit")"
  deny_paths="$(systemctl show -p InaccessiblePaths --value "$unit")"
  for path in /var/lib/efhc-drive/inbox /var/lib/efhc-drive/status; do
    [[ "$write_paths" == *"$path"* ]] || exit 1
  done
  for path in /var/lib/efhc-drive/config /var/lib/efhc-drive/state /var/lib/efhc-drive/worker.key; do
    [[ "$deny_paths" == *"$path"* ]] || exit 1
  done
done
[[ "$(systemctl show -p RestrictAddressFamilies --value efhc-backup-broker.service)" == AF_UNIX ]] || exit 1
# No force stop or timer restart; a running backup finishes normally.
idle_reload || { echo 'Broker did not reach safe idle restart; retry setup later.' >&2; exit 1; }
systemctl is-active --quiet efhc-backup-broker.service
systemctl is-active --quiet efhc-backup-drive.service
if [[ -e /etc/efhc-drive-enabled || -L /etc/efhc-drive-enabled ]]; then
  root_file /etc/efhc-drive-enabled || exit 1
else
  (set -o noclobber; : > /etc/efhc-drive-enabled)
fi
printf '[EFHC] Drive spool sandbox access verified.\n' || true
