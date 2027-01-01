#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"

[[ $# -eq 1 && "$1" == --confirm-app-only ]] || fail 'Usage: rollback_release.sh --confirm-app-only'
prepare_release_home
active_release
use_project existing
use_managed_env
state="$release_home/update.state"
check_private_file "$state"
mapfile -t last_update < "$state"
[[ "${#last_update[@]}" == 3 ]] || fail 'Invalid update state.'
case "${last_update[0]}" in
  SUCCESS|COMMITTED|FAILED_AFTER_COMMIT|ROLLBACK_FAILED|ROLLBACK_RUNNING) ;;
  *) fail 'There is no eligible application update to roll back.' ;;
esac
version="${last_update[1]#from=}"
updated_version="${last_update[2]#to=}"
[[ "$version" =~ ^[0-9]+\.[0-9]+(\.[0-9]+(\.0[0-9]{3})?)?$ && "$updated_version" =~ ^[0-9]+\.[0-9]+(\.[0-9]+(\.0[0-9]{3})?)?$ ]] ||
  fail 'Invalid update version.'
[[ "$active_release_id" == "$version" || "$active_release_id" == "$updated_version" ]] ||
  fail 'Active release differs from the last recorded update.'
previous="$release_home/releases/$version"
candidate="$release_home/releases/$updated_version"
[[ -d "$previous" && ! -L "$previous" && -d "$candidate" && ! -L "$candidate" ]] ||
  fail 'A release directory is missing.'
scratch="$(mktemp -d "$release_home/.rollback.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT

package="$release_home/packages/EFHC_Bot_v${version//./_}.zip"
target_package="$release_home/packages/EFHC_Bot_v${updated_version//./_}.zip"
previous_identity="$(python3 "$script_dir/release_package.py" verify "$package" "$package.sha256" \
  --extract "$scratch/previous")"
python3 "$script_dir/release_package.py" update "$target_package" "$target_package.sha256" \
  --current "$scratch/previous" --previous-package "$package" --previous-checksum "$package.sha256" --extract "$scratch/candidate" >/dev/null
cmp -s -- "$previous/docker-compose.yml" "$candidate/docker-compose.yml" ||
  fail 'Rollback is limited to unchanged Compose topology.'
diff -qr --exclude='__pycache__' "$previous/backend/migrations" "$scratch/previous/backend/migrations" >/dev/null ||
  fail 'Previous installed migration files differ from the verified release.'

root="$previous"
cd -- "$root"
release_config "$previous_identity"
existing="$(database_volumes)"
[[ -n "$existing" ]] || fail 'Managed PostgreSQL volume is missing.'
"${compose[@]}" build migrate backend scheduler frontend
"${compose[@]}" run --rm --no-deps -T migrate python -m app.release.database_validation

mark_rollback() {
  printf '%s\nfrom=%s\nto=%s\n' "$1" "$version" "$updated_version" > "$scratch/state"
  mv -T -- "$scratch/state" "$state"
}

mark_rollback ROLLBACK_RUNNING
if ! "${compose[@]}" stop proxy frontend scheduler backend ||
   ! start_existing_database_runtime || ! verify_https; then
  "${compose[@]}" stop proxy frontend scheduler backend || true
  mark_rollback ROLLBACK_FAILED
  fail 'Application rollback failed. Existing PostgreSQL data retained.'
fi
activate_release "$previous"
mark_rollback ROLLED_BACK
printf '[EFHC] Application rolled back to %s.\n' "$version"
