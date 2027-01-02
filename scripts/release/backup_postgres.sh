#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
source "$script_dir/backup.sh"

[[ $# -eq 0 ]] || fail 'Usage: backup_postgres.sh'
prepare_release_home
active_release
use_project existing
use_managed_env
root="$active"
cd -- "$root"
release_config "$active_identity"
scratch="$(mktemp -d "$release_home/.backup.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
make_encrypted_backup
retain_newest_backups

# Only the explicitly configured host worker receives disposable encrypted
# spool copies; Google/network failures never fail the local verified backup.
if [[ "$release_home" == /opt/efhc && -f /etc/efhc-drive-enabled ]]; then
  if ! python3 "$script_dir/backup_drive_enqueue.py" "$(basename -- "$backup_artifact")"; then
    printf '[EFHC] Google Drive copy pending; local backup remains verified.\n' >&2 || true
  fi
fi
