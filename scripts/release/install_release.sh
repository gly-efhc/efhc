#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"

[[ $# -eq 3 ]] || fail 'Usage: install_release.sh RELEASE.zip RELEASE.zip.sha256 ENV_FILE'
package="$(realpath -e -- "$1")"
checksum="$(realpath -e -- "$2")"
check_private_file "$3"
configuration="$(realpath -e -- "$3")"
prepare_release_home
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
if grep -Fq 'target: /run/efhc-storage' "$root/docker-compose.yml"; then
  [[ -x "$root/scripts/release/install_storage_timer.sh" ]] ||
    fail 'Storage-enabled release is missing its host installer.'
  profile="$(python3 "$root/scripts/release/deployment_preflight.py" --profile "$configuration")"
  if [[ "$profile" == production ]]; then
    "$root/scripts/release/install_storage_timer.sh" --prepare "$project"
    storage_monitor=true
  fi
fi
retained_package "$package" "$checksum"
install -m 600 -- "$configuration" "$selected_env"
save_project
mv -T -- "$scratch/release" "$target"
root="$target"
cd -- "$root"
use_managed_env
EFHC_SOURCE_COMMIT="$identity" "$target/scripts/release/deploy.sh"
release_config "$identity"
verify_https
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
if "$storage_monitor"; then
  "$target/scripts/release/install_storage_timer.sh" --enable "$project" ||
    printf '[EFHC] Application installed; storage timer unavailable.\n' >&2
fi
