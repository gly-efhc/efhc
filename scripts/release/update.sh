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
phase=PREFLIGHT
writers_stopped=false
target_started=false
additive=false

write_state() {
  printf '%s\nfrom=%s\nto=%s\n' "$1" "$active_release_id" "${target_release_id:-unknown}" > "$scratch/state"
  mv -T -- "$scratch/state" "$state"
}

finish_update() {
  local code=$?
  trap - EXIT
  if (( code != 0 )) && [[ "$phase" != PREFLIGHT ]]; then
    if [[ "$phase" == COMMITTED || "$phase" == MIGRATING ]]; then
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

snapshot_release
identity="$(python3 "$script_dir/release_package.py" update "$package" "$checksum" \
  --current "$active" --previous-package "$active_package" --previous-checksum "$active_package.sha256" --extract "$scratch/release")"
policy="$(python3 "$script_dir/release_package.py" policy "$package" "$checksum")"
target_version="$(tr -d '\r\n' < "$scratch/release/VERSION")"
target_release_id="$(python3 "$script_dir/release_package.py" identity "$package" "$checksum")"
if [[ "$policy" == ADDITIVE_APPROVED_TABLES || "$target_release_id" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.0[0-9]{3}$ ]]; then
  cmp -s -- "$script_dir/update.sh" "$scratch/release/scripts/release/update.sh" ||
    fail 'Candidate engine differs from the verified package.'
fi
if [[ "$policy" == ADDITIVE_APPROVED_TABLES ]]; then
  additive=true
fi
target="$release_home/releases/$target_release_id"
[[ ! -e "$target" && ! -L "$target" ]] || fail 'Target release directory already exists.'
phase=PREPARING
write_state PREPARING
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
if ! "$additive"; then
  "${compose[@]}" exec -T backend python -m app.release.database_validation
fi

root="$scratch/release"
cd -- "$root"
release_config "$identity"
"${compose[@]}" build migrate backend scheduler frontend
if "$additive"; then
  # Observe the active database without writing. An existing encrypted
  # credential must be readable with its original master before generation.
  "${compose[@]}" run --rm --no-deps -T migrate python -m app.release.database_additive_upgrade --check
  python3 "$root/scripts/release/credential_env.py" "$env_file" "$scratch/next-release.env"
else
  "${compose[@]}" run --rm --no-deps -T migrate python -m app.release.database_validation
fi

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
if "$additive"; then
  write_state MIGRATING
  phase=MIGRATING
  export EFHC_ENV_FILE="$scratch/next-release.env"
  release_config "$identity"
  # Atomic database transaction. On an uncertain/committed migration or
  # activation failure, leave old writers stopped; do not drop new tables.
  "${compose[@]}" run --rm --no-deps -T migrate python -m app.release.database_additive_upgrade --apply
  "${compose[@]}" run --rm --no-deps -T migrate python -m app.release.database_validation
  mv -T -- "$scratch/next-release.env" "$release_home/shared/release.env"
  use_managed_env
fi
# The same protected HUB repair runs even on schema-identical updates.
# Old writers are stopped and a verified backup exists. A failed or
# uncertain repair follows the existing recovery state, not a restart.
release_config "$identity"
if [[ "$phase" != MIGRATING ]]; then
  write_state MIGRATING
  phase=MIGRATING
fi
"${compose[@]}" run --rm --no-deps -T migrate python -m app.release.hub_links_reconcile --apply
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
printf '[EFHC] Full release updated from %s to %s.\n' "$active_release_id" "$target_release_id"
