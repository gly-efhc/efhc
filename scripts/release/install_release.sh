#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"

import_database=false
if [[ $# -eq 7 && "$4" == --import-db &&
      "$7" == --confirm-source-stopped ]]; then
  (( EUID == 0 )) || fail 'Initial DB import requires local root.'
  import_database=true
  check_private_file "$5"
  check_private_file "$6"
  archive="$(realpath -e -- "$5")"
  old_key="$(realpath -e -- "$6")"
elif [[ $# -ne 3 ]]; then
  fail 'Usage: install_release.sh RELEASE.zip RELEASE.zip.sha256 ENV_FILE [--import-db ARCHIVE OLD_KEY --confirm-source-stopped]'
fi
package="$(realpath -e -- "$1")"
checksum="$(realpath -e -- "$2")"
check_private_file "$3"
configuration="$(realpath -e -- "$3")"
prepare_release_home
[[ ! -e "$release_home/shared/initial-import.json" && ! -L "$release_home/shared/initial-import.json" ]] || fail 'Prior commissioning operation requires operator review.'
[[ ! -e "$release_home/current" && ! -L "$release_home/current" ]] || fail 'An active release already exists.'
use_project new
use_managed_env
[[ ! -e "$EFHC_ENV_FILE" && ! -L "$EFHC_ENV_FILE" ]] || fail 'Managed release configuration already exists.'
scratch="$(mktemp -d "$release_home/.install.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
snapshot_release
identity="$(python3 "$script_dir/release_package.py" verify "$package" "$checksum" --extract "$scratch/release")"
target_version="$(tr -d '\r\n' < "$scratch/release/VERSION")"
target="$release_home/releases/$target_version"
[[ ! -e "$target" && ! -L "$target" ]] || fail 'Target release directory already exists.'
selected_env="$EFHC_ENV_FILE"
root="$scratch/release"
cd -- "$root"
export EFHC_ENV_FILE="$configuration"
release_config "$identity"
existing="$(database_volumes)"
[[ -z "$existing" ]] || fail 'Managed install requires a new PostgreSQL volume.'
storage_monitor=false
profile="$(python3 "$root/scripts/release/deployment_preflight.py" --profile "$configuration")"
if [[ "$profile" == production ]]; then
  setup_containers="$(docker ps -aq --filter label=org.efhc.initial-setup)"
  [[ -z "$setup_containers" ]] || fail 'Temporary setup must be closed before deployment.'
fi
if grep -Fq 'target: /run/efhc-storage' "$root/docker-compose.yml"; then
  [[ -x "$root/scripts/release/install_storage_timer.sh" ]] ||
    fail 'Storage-enabled release is missing its host installer.'
  if [[ "$profile" == production ]]; then
    "$root/scripts/release/install_storage_timer.sh" --prepare "$project"
    storage_monitor=true
  fi
fi
if "$import_database"; then
  # A label-only search does not exclude a pre-existing unmanaged volume
  # named like the canonical Compose volume.
  fresh_import_project() {
    local objects
    objects="$(docker ps -aq --filter "label=com.docker.compose.project=$project")"
    [[ -z "$objects" ]] || fail 'Import target has containers.'
    objects="$(docker volume ls --quiet --filter "label=com.docker.compose.project=$project")"
    [[ -z "$objects" ]] || fail 'Import target has volumes.'
    objects="$(docker network ls --quiet --filter "label=com.docker.compose.project=$project")"
    [[ -z "$objects" ]] || fail 'Import target has networks.'
    objects="$(docker volume ls --format '{{.Name}}')"
    if grep -Fxq "${project}_efhc_postgres_data" <<< "$objects"; then
      fail 'Import target PostgreSQL volume already exists.'
    fi
  }
  fresh_import_project
  source "$script_dir/database_import_stage.sh"
  check_private_file "$release_home/shared/backup.key"
  [[ "$old_key" != "$release_home/shared/backup.key" ]] &&
  ! cmp -s -- "$old_key" "$release_home/shared/backup.key" ||
    fail 'Supply the old host key separately.'
  [[ "$(stat -c '%s' -- "$old_key")" -ge 32 &&
     "$(stat -c '%s' -- "$old_key")" -le 4096 ]] ||
    fail 'Invalid old backup key.'
  [[ "$target_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] ||
    fail 'DB import requires signed SFX SemVer.'
  # Bound expansion, preserving space for staging and canonical databases.
  free_bytes="$(df --output=avail -B1 "$scratch" | tail -n 1 | tr -d ' ')"
  [[ "$free_bytes" =~ ^[0-9]+$ ]] || fail 'Storage capacity unavailable.'
  limit=$(( free_bytes / 8 ))
  [[ "$limit" -gt 1048576 &&
     "$(stat -c '%s' -- "$archive")" -le "$limit" ]] ||
    fail 'Insufficient protected storage for DB import.'
  install -m 600 -- "$archive" "$scratch/database.tar.gz.enc"
  install -m 600 -- "$old_key" "$scratch/old-key"
  mkdir -m 700 -- "$scratch/import-gnupg"
  (
    ulimit -f "$((limit / 1024))"
    gpg --no-options --homedir "$scratch/import-gnupg" --batch \
      --quiet --pinentry-mode loopback --passphrase-file "$scratch/old-key" \
      --no-symkey-cache --status-fd 3 --output "$scratch/database.tar.gz" \
      --decrypt "$scratch/database.tar.gz.enc" 3> "$scratch/gpg-status"
  ) || fail 'Unable to decrypt authenticated database backup.'
  rm -- "$scratch/old-key"
  grep -q '^\[GNUPG:\] DECRYPTION_OKAY$' "$scratch/gpg-status" &&
  grep -q '^\[GNUPG:\] GOODMDC$' "$scratch/gpg-status" &&
  grep -Eq '^\[GNUPG:\] DECRYPTION_INFO 2 9( |$)' "$scratch/gpg-status" ||
    fail 'Database backup requires authenticated AES256 encryption.'
  config_hash="$(sha256sum -- "$configuration" | cut -d' ' -f1)"
  key_hash="$(sha256sum -- "$release_home/shared/backup.key" | cut -d' ' -f1)"
  python3 "$script_dir/database_import_bundle.py" extract \
    "$scratch/database.tar.gz" "$scratch/import-payload" \
    --expected-version "$target_version" --database-major 19 --limit "$limit"
  stage_database_import "$scratch/import-payload/postgres.dump" \
    "$scratch/verified.dump" "$scratch/verified.digest"
  fresh_import_project
  python3 "$script_dir/database_import_bundle.py" begin "$release_home" \
    "$target_version" "$identity" "$config_hash" --confirm-source-stopped
  python3 "$script_dir/database_import_bundle.py" advance "$release_home" pending validated
fi
retained_package "$package" "$checksum"
install -m 600 -- "$configuration" "$selected_env"
save_project
mv -T -- "$scratch/release" "$target"
root="$target"
cd -- "$root"
use_managed_env
if "$import_database"; then
  release_config "$identity"
  fresh_import_project
  [[ "$(sha256sum -- "$env_file" | cut -d' ' -f1)" == "$config_hash" &&
     "$(sha256sum -- "$release_home/shared/backup.key" | cut -d' ' -f1)" == "$key_hash" ]] ||
    fail 'New release settings or key changed during commissioning.'
  "${compose[@]}" build migrate backend scheduler frontend
  "${compose[@]}" up --detach --wait --wait-timeout 240 db
  destination="$(postgres psql --no-psqlrc -v ON_ERROR_STOP=1 -Atc 'SELECT current_database()')"
  [[ "$destination" =~ ^[a-zA-Z0-9_]+$ ]] || fail 'Invalid PostgreSQL database name.'
  [[ "$(postgres psql --no-psqlrc -v ON_ERROR_STOP=1 -Atc \
    "SELECT count(*) FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' AND nspname NOT IN ('information_schema', 'public')")" == 0 ]] ||
    fail 'Initial import database is not empty.'
  postgres pg_restore --exit-on-error --single-transaction --no-owner --no-acl \
    --dbname="$destination" < "$scratch/verified.dump"
  "${compose[@]}" run --rm --no-deps -T --entrypoint python migrate \
    -m app.release.initial_import_validation > "$scratch/destination.digest"
  cmp -s "$scratch/verified.digest" "$scratch/destination.digest" ||
    fail 'Destination data differs from validated staging data.'
  python3 "$script_dir/database_import_bundle.py" advance "$release_home" validated committed
  if ! start_existing_database_runtime || ! verify_https; then
    "${compose[@]}" stop proxy frontend scheduler backend
    fail 'Validated import retained; runtime stopped after failed validation.'
  fi
else
  EFHC_SOURCE_COMMIT="$identity" "$target/scripts/release/deploy.sh"
  release_config "$identity"
  verify_https
fi
# Stable CLI points to the active release, never to the temporary SFX directory.
bin="$release_home/bin"
mkdir -m 700 -p -- "$bin"
[[ ! -L "$bin" && -O "$bin" ]] || fail 'Invalid updater directory.'
mode="$(stat -c '%a' -- "$bin")"
(( (8#$mode & 8#077) == 0 )) || fail 'Updater directory must have owner-only permissions.'
link="$bin/efhc-update"
if [[ -e "$link" || -L "$link" ]]; then
  [[ -L "$link" && "$(readlink -- "$link")" == ../current/scripts/release/efhc-update ]] ||
    fail 'Existing updater path requires operator review.'
else
  ln -s ../current/scripts/release/efhc-update "$link"
fi
activate_release "$target"
storage_ready=false
if "$storage_monitor"; then
  if "$target/scripts/release/install_storage_timer.sh" --enable "$project"; then
    storage_ready=true
  else
    printf '[EFHC] Application installed; storage timer unavailable.\n' >&2
  fi
fi
# Broker installation obtains its own managed lock (and timer lock).
# The running application remains activated if provisioning fails.
if [[ "$profile" == production && "$release_home" == /opt/efhc ]]; then
  flock -u "$release_lock"
  exec {release_lock}>&-
  if ! "$storage_ready" || ! bash "$target/scripts/release/install_backup_broker.sh" --enable; then
    printf '[EFHC] Application installed; backup service/timer unavailable.\n' >&2
  fi
fi

