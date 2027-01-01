#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
source "$script_dir/backup.sh"

[[ $# -eq 3 && "$1" == --confirm-empty-target ]] ||
  fail 'Usage: restore_postgres.sh --confirm-empty-target BACKUP.tar.gz.enc BACKUP.tar.gz.enc.sha256'
ciphertext="$(realpath -e -- "$2")"
checksum="$(realpath -e -- "$3")"
name="$(basename -- "$ciphertext")"
[[ "$name" =~ ^efhc-recovery-[0-9]{8}T[0-9]{6}Z-[a-zA-Z0-9]+\.tar\.gz\.enc$ ]] || fail 'Invalid encrypted backup name.'
[[ "$(stat -c '%s' -- "$checksum")" -le 256 ]] || fail 'Invalid encrypted backup checksum.'

prepare_release_home
[[ ! -e "$release_home/current" && ! -L "$release_home/current" ]] || fail 'Recovery requires a separate release home.'
use_project new
use_managed_env
[[ ! -e "$EFHC_ENV_FILE" && ! -L "$EFHC_ENV_FILE" ]] || fail 'Recovery target already has configuration.'
scratch="$(mktemp -d "$release_home/.restore.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
# Read a private snapshot so the files verified here are the files decrypted.
install -m 600 -- "$ciphertext" "$scratch/$name"
install -m 600 -- "$checksum" "$scratch/$name.sha256"
[[ "$(cd -- "$scratch" && sha256sum -- "$name")" == "$(cat -- "$scratch/$name.sha256")" ]] ||
  fail 'Encrypted backup checksum mismatch.'
setup_encryption
"${gpg_command[@]}" --no-symkey-cache --output "$scratch/recovery.tar.gz" --decrypt "$scratch/$name"
package="$(python3 "$script_dir/recovery_bundle.py" "$scratch/recovery.tar.gz" "$scratch/payload")"
identity="$(python3 "$script_dir/release_package.py" verify "$package" "$package.sha256" --extract "$scratch/release")"
target_version="$(tr -d '\r\n' < "$scratch/release/VERSION")"
target_release_id="$(python3 "$script_dir/release_package.py" identity "$package" "$package.sha256")"
target="$release_home/releases/$target_release_id"
[[ ! -e "$target" && ! -L "$target" ]] || fail 'Recovery target version already exists.'
root="$scratch/release"
cd -- "$root"
selected_env="$EFHC_ENV_FILE"
export EFHC_ENV_FILE="$scratch/payload/release.env"
release_config "$identity"
existing="$(database_volumes)"
[[ -z "$existing" ]] || fail 'Recovery requires a new PostgreSQL volume.'
storage_monitor=false
if grep -Fq 'target: /run/efhc-storage' "$root/docker-compose.yml"; then
  [[ -x "$root/scripts/release/install_storage_timer.sh" ]] ||
    fail 'Storage-enabled release is missing its host installer.'
  profile="$(python3 "$root/scripts/release/deployment_preflight.py" --profile "$EFHC_ENV_FILE")"
  if [[ "$profile" == production ]]; then
    "$root/scripts/release/install_storage_timer.sh" --prepare "$project"
    storage_monitor=true
  fi
fi

retained_package "$package" "$package.sha256"
install -m 600 -- "$env_file" "$selected_env"
save_project
mv -T -- "$root" "$target"
root="$target"
cd -- "$root"
use_managed_env
release_config "$identity"
"${compose[@]}" build migrate backend scheduler frontend
"${compose[@]}" up --detach --wait --wait-timeout 240 db
postgres pg_restore --list < "$scratch/payload/postgres.dump" >/dev/null
[[ "$(postgres psql --no-psqlrc -v ON_ERROR_STOP=1 -Atc \
  "SELECT count(*) FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' AND nspname NOT IN ('information_schema', 'public')")" == 0 ]] ||
  fail 'Recovery database is not empty.'
destination="$(postgres psql --no-psqlrc -v ON_ERROR_STOP=1 -Atc 'SELECT current_database()')"
[[ "$destination" =~ ^[a-zA-Z0-9_]+$ ]] || fail 'Invalid PostgreSQL database name.'
postgres pg_restore --exit-on-error --single-transaction --no-owner --no-acl \
  --dbname="$destination" < "$scratch/payload/postgres.dump"
"${compose[@]}" run --rm --no-deps -T migrate python -m app.release.database_validation
if [[ -f "$root/backend/app/release/database_additive_upgrade.py" ]]; then
  "${compose[@]}" run --rm --no-deps -T migrate python -m app.release.database_additive_upgrade --verify-credentials
fi
if ! start_existing_database_runtime || ! verify_https; then
  "${compose[@]}" stop proxy frontend scheduler backend
  fail 'Recovered database retained. Application services stopped after failed validation.'
fi
activate_release "$target"
if "$storage_monitor"; then
  "$target/scripts/release/install_storage_timer.sh" --enable "$project" ||
    printf '[EFHC] Application recovered; storage timer unavailable.\n' >&2
fi
printf '[EFHC] Recovered full release %s from an encrypted backup.\n' "$target_version"
