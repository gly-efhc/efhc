#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"

[[ $# -eq 1 && "$1" == --confirm-schedule ]] || fail 'Usage: sudo install_backup_timer.sh --confirm-schedule'
(( EUID == 0 )) || fail 'Run the timer installer as root.'
[[ "${EFHC_RELEASE_HOME:-/opt/efhc}" == /opt/efhc ]] || fail 'The system units use /opt/efhc.'
prepare_release_home
active_release
use_project existing
[[ "$active/scripts/release" == "$script_dir" ]] || fail 'Use the installer from the active managed release.'
key="$release_home/shared/backup.key"
check_private_file "$key"
[[ "$(stat -c '%s' -- "$key")" -ge 32 ]] || fail 'Recovery key must contain at least 32 bytes.'

units=(efhc-backup.service efhc-backup.timer efhc-restore-drill.service efhc-restore-drill.timer)
files=()
for unit in "${units[@]}"; do
  files+=("$script_dir/systemd/$unit")
done
systemd-analyze verify "${files[@]}"
install -m 644 -- "${files[@]}" /etc/systemd/system/
systemctl daemon-reload
flock -u "$release_lock"
exec {release_lock}>&-
systemctl enable --now efhc-backup.timer efhc-restore-drill.timer
systemctl is-enabled efhc-backup.timer efhc-restore-drill.timer
systemctl is-active efhc-backup.timer efhc-restore-drill.timer
