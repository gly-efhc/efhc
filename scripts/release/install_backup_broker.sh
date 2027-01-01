#!/usr/bin/env bash
# Explicit owner-authorized host provisioning; no automatic live invocation.
set -euo pipefail
umask 077
script_dir="$(cd -- "$(dirname -- "$0")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
[[ $# -eq 1 && "$1" == --enable ]] ||
  fail 'Usage: sudo install_backup_broker.sh --enable'
(( EUID == 0 )) || fail 'Backup broker setup requires root.'
export EFHC_RELEASE_HOME=/opt/efhc
prepare_release_home
active_release
[[ "$(realpath -e -- "$active/scripts/release")" == "$script_dir" ]] ||
  fail 'Use the active verified release.'
use_project existing
for directory in /run/efhc-storage "/run/efhc-storage/$project"; do
  [[ -d "$directory" && ! -L "$directory" && -O "$directory" ]] ||
    fail 'Expected existing root-controlled storage mount.'
  mode="$(stat -c '%a' -- "$directory")"
  (( (8#$mode & 8#022) == 0 )) || fail 'Storage mount is writable by others.'
done
check_private_file "$release_home/shared/backup.key"
source="$script_dir/systemd/efhc-backup-broker.service"
target=/etc/systemd/system/efhc-backup-broker.service
systemd-analyze verify "$source"
if [[ -e "$target" || -L "$target" ]]; then
  [[ -f "$target" && ! -L "$target" && -O "$target" ]] ||
    fail 'Existing broker unit requires operator review.'
  mode="$(stat -c '%a' -- "$target")"
  (( (8#$mode & 8#022) == 0 )) &&
    cmp -s -- "$source" "$target" ||
    fail 'Existing broker unit requires operator review.'
else
  install -m 644 -o root -g root -- "$source" "$target"
fi
systemctl daemon-reload
flock -u "$release_lock"
exec {release_lock}>&-
systemctl enable efhc-backup-broker.service
systemctl restart efhc-backup-broker.service
systemctl is-enabled efhc-backup-broker.service
systemctl is-active efhc-backup-broker.service
# OWNER approved the existing one-per-day policy; do not redefine the timer.
"$script_dir/install_backup_timer.sh" --confirm-schedule
