#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
source "$script_dir/backup.sh"

[[ $# -eq 3 && "$1" == --commit ]] ||
  fail 'Usage: update.sh --commit RELEASE.zip RELEASE.zip.sha256'
package="$(realpath -e -- "$2")"
checksum="$(realpath -e -- "$3")"
prepare_release_home
active_release
use_project existing
use_managed_env
state="$release_home/update.state"
[[ ! -L "$state" ]] || fail 'Invalid update state file.'
if [[ -f "$state" ]]; then
  case "$(head -n 1 -- "$state")" in
    SUCCESS|FAILED_BEFORE_COMMIT|ROLLED_BACK) ;;
    *) fail 'A previous update needs operator recovery before another attempt.' ;;
  esac
fi
# A prior verified generation is required even for direct engine invocation.
root="$active"
cd -- "$root"
release_config "$active_identity"
require_verified_backup
scratch="$(mktemp -d "$release_home/.update.XXXXXXXX")"
phase=PREPARING
writers_stopped=false
target_started=false

write_state() {
  printf '%s\nfrom=%s\nto=%s\n' "$1" "$active_version" "${target_version:-unknown}" > "$scratch/state"
  mv -T -- "$scratch/state" "$state"
}

finish_update() {
  local code=$?
  trap - EXIT
  if (( code != 0 )); then
    if [[ "$phase" == COMMITTED ]]; then
      if "$target_started"; then
        "${compose[@]}" stop proxy frontend scheduler backend || true
      fi
      write_state FAILED_AFTER_COMMIT
    elif "$writers_stopped"; then
      if "${old_compose[@]}" start backend scheduler frontend proxy; then
        write_state FAILED_BEFORE_COMMIT
      else
        write_state ACTIVE_RESTART_FAILED
      fi
    else
      write_state FAILED_BEFORE_COMMIT
    fi
  fi
  rm -rf -- "$scratch"
  exit "$code"
}
trap finish_update EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

write_state PREPARING
snapshot_release
identity="$(python3 "$script_dir/release_package.py" update "$package" "$checksum" \
  --current "$active" --extract "$scratch/release")"
target_version="$(tr -d '\r\n' < "$scratch/release/VERSION")"
target="$release_home/releases/$target_version"
[[ ! -e "$target" && ! -L "$target" ]] || fail 'Target release directory already exists.'
# This path supports only unchanged infrastructure and migrations. Provider
# changes and database-changing policy require a separately verified path.
cmp -s -- "$active/docker-compose.yml" "$scratch/release/docker-compose.yml" ||
  fail 'The database/Compose topology differs from the active release.'

root="$active"
cd -- "$root"
release_config "$active_identity"
old_compose=("${compose[@]}")
existing="$(database_volumes)"
[[ -n "$existing" ]] || fail 'Managed PostgreSQL volume is missing.'
"${compose[@]}" exec -T backend python -m app.release.database_validation

root="$scratch/release"
cd -- "$root"
release_config "$identity"
"${compose[@]}" build migrate backend scheduler frontend
"${compose[@]}" run --rm --no-deps -T migrate python -m app.release.database_validation

root="$active"
cd -- "$root"
release_config "$active_identity"
writers_stopped=true
"${compose[@]}" stop proxy frontend scheduler backend
make_encrypted_backup
retain_newest_backups

retained_package "$package" "$checksum"
root="$scratch/release"
cd -- "$root"
release_config "$identity"
write_state COMMITTED
phase=COMMITTED
mv -T -- "$root" "$target"
root="$target"
cd -- "$root"
release_config "$identity"
target_started=true
start_existing_database_runtime
verify_https
activate_release "$target"
write_state SUCCESS
printf '[EFHC] Full release updated from %s to %s.\n' "$active_version" "$target_version"
