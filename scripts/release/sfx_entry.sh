#!/usr/bin/env bash
# Entry point for an externally authenticated release payload.
# This is not a substitute for verification of the outer SFX signature.
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"

[[ $# -ge 2 ]] || fail 'Usage: sfx_entry.sh RELEASE.zip RELEASE.zip.sha256 [--inspect | --apply [--env-file FILE]]'
package="$(realpath -e -- "$1")"
checksum="$(realpath -e -- "$2")"
shift 2
action="${1:---inspect}"
if (( $# )); then shift; fi
case "$action" in
  --inspect) [[ $# -eq 0 ]] || fail 'Unexpected inspection arguments.' ;;
  --apply) [[ $# -eq 0 || ( $# -eq 2 && "$1" == --env-file ) ]] || fail 'Invalid apply arguments.' ;;
  *) fail 'Unknown SFX action.' ;;
esac

identity="$(python3 "$script_dir/release_package.py" verify "$package" "$checksum")"
name="$(basename -- "$package")"
[[ "$name" =~ ^EFHC_Bot_v([0-9]+)_([0-9]+)\.zip$ ]] || fail 'Invalid release package name.'
target_version="${BASH_REMATCH[1]}.${BASH_REMATCH[2]}"
if [[ "$action" == --inspect ]]; then
  printf '[EFHC] Verified inner package: %s (%s). No host changes.\n' "$target_version" "$identity"
  exit 0
fi

# The existing managed release lock owns every mutation. Release it only
# before handing control to the canonical engine, which acquires it itself
# and revalidates the active state and a private snapshot of the package.
if (( $# )); then
  check_private_file "$2"
  configuration="$(realpath -e -- "$2")"
  python3 "$script_dir/deployment_preflight.py" "$configuration"
else
  [[ -L "${EFHC_RELEASE_HOME:-/opt/efhc}/current" ]] || fail 'First installation requires --env-file with an owner-only configuration.'
fi
prepare_release_home
if [[ ! -e "$release_home/current" && ! -L "$release_home/current" ]]; then
  [[ $# -eq 2 ]] || fail 'First installation requires --env-file with an owner-only configuration.'
  [[ ! -e "$release_home/shared/release.env" && ! -L "$release_home/shared/release.env" ]] ||
    fail 'Incomplete installation requires operator recovery.'
  flock -u "$release_lock"
  exec {release_lock}>&-
  exec "$script_dir/install_release.sh" "$package" "$checksum" "$configuration"
fi

[[ $# -eq 0 ]] || fail 'Updates preserve the managed configuration; --env-file is not allowed.'
active_release
state="$release_home/update.state"
[[ ! -L "$state" ]] || fail 'Invalid update state.'
if [[ -f "$state" ]]; then
  case "$(head -n 1 -- "$state")" in
    SUCCESS|FAILED_BEFORE_COMMIT|ROLLED_BACK) ;;
    *) fail 'Pending operation requires operator recovery.' ;;
  esac
fi
if [[ "$target_version" == "$active_version" ]]; then
  [[ "$identity" == "$active_identity" ]] && cmp -s -- "$package" "$active_package" &&
    cmp -s -- "$checksum" "$active_package.sha256" || fail 'Same VERSION has different release bytes.'
  printf '[EFHC] IDEMPOTENT_NOOP: %s is already installed.\n' "$active_version"
  exit 0
fi
# Do not touch update.state for a stale or non-sequential candidate.
python3 - "$active_version" "$target_version" <<'PY' || fail 'Only the next sequential release is supported.'
import sys
before, after = (tuple(map(int, value.split("."))) for value in sys.argv[1:])
sys.exit(after != (before[0], before[1] + 1))
PY
check_private_file "$release_home/shared/release.env"
python3 "$script_dir/deployment_preflight.py" "$release_home/shared/release.env"
engine="$active/scripts/release/update.sh"
[[ -f "$engine" && -x "$engine" && ! -L "$engine" ]] || fail 'Managed update engine is unavailable.'
flock -u "$release_lock"
exec {release_lock}>&-
exec "$engine" --commit "$package" "$checksum"
