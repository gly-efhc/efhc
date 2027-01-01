#!/usr/bin/env bash
# Read-only capacity check before a manually requested backup.
set -euo pipefail
umask 077
script_dir="$(cd -- "$(dirname -- "$0")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
[[ $# -eq 0 ]] || fail 'Usage: backup_capacity_probe.sh'
(( EUID == 0 )) || fail 'Backup capacity requires root.'
export EFHC_RELEASE_HOME=/opt/efhc
prepare_release_home
active_release
[[ "$(realpath -e -- "$active/scripts/release")" == "$script_dir" ]] ||
  fail 'Use the active verified release.'
use_project existing
use_managed_env
root="$active"
cd -- "$root"
release_config "$active_identity"
size="$(postgres psql --no-psqlrc --tuples-only --no-align --command \
  'SELECT pg_database_size(current_database())')"
package_size="$(stat -c '%s' -- "$active_package")"
[[ "$size" =~ ^[0-9]+$ && "$package_size" =~ ^[0-9]+$ ]] ||
  fail 'Backup capacity unavailable.'
printf 'EFHC_CAPACITY %s %s\n' "$size" "$package_size"
