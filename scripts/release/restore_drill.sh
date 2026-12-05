#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
source "$script_dir/backup.sh"

[[ $# -eq 0 ]] || fail 'Usage: restore_drill.sh'
prepare_release_home
use_project existing
source_project="$project"
scratch="$(mktemp -d "$release_home/.drill.XXXXXXXX")"
project="efhc-restore-drill-${scratch##*.}"
project="${project,,}"
cleanup_stack=false

cleanup() {
  local status=$?
  trap - EXIT
  if "$cleanup_stack" && ! "${compose[@]}" down --volumes --remove-orphans; then
    printf '[EFHC] Cleanup failed for isolated project %s.\n' "$project" >&2
    status=1
  fi
  rm -rf -- "$scratch"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

[[ "$project" != "$source_project" ]] || fail 'Restore drill project matches the active project.'
# Copy the latest complete generation under the shared update lock. A failed
# checksum on that generation is an error rather than a fallback to older data.
artifact=
while IFS= read -r name; do
  [[ "$name" =~ ^efhc-recovery-[0-9]{8}T[0-9]{6}Z-[a-zA-Z0-9]+\.tar\.gz\.enc$ ]] || continue
  candidate="$release_home/backups/$name"
  [[ -f "$candidate.sha256" ]] || continue
  check_private_file "$candidate"
  check_private_file "$candidate.sha256"
  [[ "$(stat -c '%s' -- "$candidate.sha256")" -le 256 ]] || fail 'Invalid encrypted backup checksum.'
  install -m 600 -- "$candidate" "$scratch/$name"
  install -m 600 -- "$candidate.sha256" "$scratch/$name.sha256"
  artifact="$scratch/$name"
  break
done < <(find "$release_home/backups" -maxdepth 1 -type f -printf '%f\n' | LC_ALL=C sort -r)
[[ -n "$artifact" ]] || fail 'No encrypted backup generation is available.'
flock -u "$release_lock"
exec {release_lock}>&-
[[ "$(cd -- "$scratch" && sha256sum -- "$name")" == "$(cat -- "$artifact.sha256")" ]] ||
  fail 'Encrypted backup checksum mismatch.'

setup_encryption
"${gpg_command[@]}" --no-symkey-cache --output "$scratch/recovery.tar.gz" --decrypt "$artifact"
package="$(python3 "$script_dir/recovery_bundle.py" "$scratch/recovery.tar.gz" "$scratch/payload")"
identity="$(python3 "$script_dir/release_package.py" verify "$package" "$package.sha256" --extract "$scratch/release")"
# The saved configuration was authenticated as part of the bundle. Database
# credentials and application settings for this run come from the drill only.
rm -- "$scratch/payload/release.env" "$scratch/recovery.tar.gz"
EFHC_DRILL_DB_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
export EFHC_DRILL_DB_PASSWORD
export EFHC_DRILL_SOURCE_COMMIT="$identity" EFHC_DRILL_SOURCE_DIR="$scratch/release"
compose=(docker compose --env-file /dev/null --file "$script_dir/compose.restore-drill.yml" --project-name "$project")

for resource in ps network volume; do
  case "$resource" in
    ps) existing="$(docker ps -aq --filter "label=com.docker.compose.project=$project")" ;;
    *) existing="$(docker "$resource" ls --quiet --filter "label=com.docker.compose.project=$project")" ;;
  esac
  [[ -z "$existing" ]] || fail 'Temporary Compose project already has resources.'
done
cleanup_stack=true
if ! docker image inspect "efhc-backend:$identity" >/dev/null 2>&1; then
  "${compose[@]}" build validator
fi
"${compose[@]}" up --detach --wait --wait-timeout 120 db
if ! "${compose[@]}" exec -T db pg_restore --exit-on-error --single-transaction --no-owner --no-acl \
  --username=efhc_restore_drill --dbname=efhc_restore_drill \
  < "$scratch/payload/postgres.dump" 2> "$scratch/restore.error"; then
  fail 'PostgreSQL rejected the verified dump during the isolated restore drill.'
fi
"${compose[@]}" run --rm --no-deps -T validator
"${compose[@]}" down --volumes --remove-orphans
cleanup_stack=false
printf '[EFHC] Isolated restore drill passed for generation %s.\n' "$name"
