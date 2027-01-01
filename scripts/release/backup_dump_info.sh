#!/usr/bin/env bash
# Fixed root-only pg_restore metadata reader. Caller holds managed lifecycle lock.
set -euo pipefail
umask 077
script_dir="$(cd -- "$(dirname -- "$0")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
[[ $# -eq 0 ]] || fail 'Usage: backup_dump_info.sh'
(( EUID == 0 )) || fail 'Backup metadata requires root.'
release_home=/opt/efhc
[[ -d "$release_home" && ! -L "$release_home" && -O "$release_home" ]] ||
  fail 'Invalid managed release home.'
active_release
[[ "$(realpath -e -- "$active/scripts/release")" == "$script_dir" ]] ||
  fail 'Use the active verified release.'
use_project existing
use_managed_env
root="$active"
cd -- "$root"
release_config "$active_identity"
postgres pg_restore --list
