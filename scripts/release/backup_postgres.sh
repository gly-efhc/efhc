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
