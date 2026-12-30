#!/usr/bin/env bash
# Internal first-install/recovery operation, not an additional OWNER input.
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"

[[ $# -eq 2 && ( "$1" == --prepare || "$1" == --enable ) ]] ||
  fail 'Usage: install_storage_timer.sh --prepare|--enable PROJECT'
(( EUID == 0 )) || fail 'Storage metric setup requires root.'
project="$2"
[[ "$project" =~ ^[a-z0-9][a-z0-9_-]{0,127}$ ]] ||
  fail 'Invalid Compose project name.'
release_home="${EFHC_RELEASE_HOME:-/opt/efhc}"

secure_directory() {
  local path="$1" mode
  if [[ -e "$path" || -L "$path" ]]; then
    [[ -d "$path" && ! -L "$path" && -O "$path" ]] ||
      fail 'Metric directory must be root-controlled.'
    mode="$(stat -c '%a' -- "$path")"
    (( (8#$mode & 8#022) == 0 )) ||
      fail 'Metric directory must not be group/world writable.'
  else
    install -d -m 755 -o root -g root -- "$path"
  fi
}

install_checked() {
  local source="$1" target="$2" mode
  if [[ -e "$target" || -L "$target" ]]; then
    [[ -f "$target" && ! -L "$target" && -O "$target" ]] ||
      fail 'Existing storage monitor configuration requires review.'
    mode="$(stat -c '%a' -- "$target")"
    (( (8#$mode & 8#022) == 0 )) &&
      cmp -s -- "$source" "$target" ||
      fail 'Existing storage monitor configuration requires review.'
  else
    install -m 644 -o root -g root -- "$source" "$target"
  fi
}

if [[ "$1" == --prepare ]]; then
  secure_directory /run/efhc-storage
  secure_directory "/run/efhc-storage/$project"
  # A new install/recovery cannot inherit a previous database observation.
  rm -f -- "/run/efhc-storage/$project/status.json"
  scratch="$(mktemp -d)"
  trap 'rm -rf -- "$scratch"' EXIT
  # tmpfiles recreates the bind source on boot before Docker starts.
  printf 'd /run/efhc-storage 0755 root root -\nd /run/efhc-storage/%s 0755 root root -\n' \
    "$project" > "$scratch/efhc-storage.conf"
  install_checked "$scratch/efhc-storage.conf" \
    "/etc/tmpfiles.d/efhc-storage-$project.conf"
  if [[ "$release_home" != /opt/efhc ]]; then
    printf '[EFHC] Nonstandard release home: storage timer unavailable.\n' >&2
    exit 0
  fi
  units=(efhc-storage-metric.service efhc-storage-metric.timer)
  files=()
  for unit in "${units[@]}"; do
    files+=("$script_dir/systemd/$unit")
  done
  systemd-analyze verify "${files[@]}"
  for unit in "${units[@]}"; do
    install_checked "$script_dir/systemd/$unit" "/etc/systemd/system/$unit"
  done
  systemctl daemon-reload
  exit 0
fi

[[ "$release_home" == /opt/efhc ]] || exit 0
check_private_file "$release_home/shared/compose-project"
[[ "$(cat -- "$release_home/shared/compose-project")" == "$project" ]] ||
  fail 'Metric service project differs from managed installation.'
[[ "$(realpath -e -- "$release_home/current/scripts/release")" == "$script_dir" ]] ||
  fail 'Use the active verified release for metrics.'
systemctl enable --now efhc-storage-metric.timer
systemctl is-enabled efhc-storage-metric.timer
systemctl is-active efhc-storage-metric.timer
# Unavailable first observation does not invalidate the installed application.
systemctl start efhc-storage-metric.service ||
  printf '[EFHC] Storage observation unavailable; timer will retry.\n' >&2
