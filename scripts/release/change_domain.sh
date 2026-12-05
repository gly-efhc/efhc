#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"

[[ $# -eq 3 && "$1" == --apply ]] || fail 'Usage: change_domain.sh --apply APP_DOMAIN API_DOMAIN'
app="${2,,}"
api="${3,,}"
prepare_release_home
active_release
use_project existing
use_managed_env
managed_env="$EFHC_ENV_FILE"
check_private_file "$managed_env"
root="$active"
cd -- "$root"
release_config "$active_identity"

pending="$release_home/shared/domain-change.pending"
[[ ! -e "$pending" && ! -L "$pending" ]] || fail 'A previous domain change needs operator recovery.'
if [[ -f "$release_home/update.state" ]]; then
  case "$(head -n 1 -- "$release_home/update.state")" in
    SUCCESS|FAILED_BEFORE_COMMIT|ROLLED_BACK) ;;
    *) fail 'A previous release update needs operator recovery.' ;;
  esac
fi

scratch="$(mktemp -d "$release_home/shared/.domain.XXXXXXXX")"
applying=false
cleanup() {
  local result=$?
  trap - EXIT
  if "$applying"; then
    if ! mv -T -- "$scratch/previous.env" "$managed_env"; then
      printf '[EFHC] Previous configuration retained at %s.\n' "$scratch/previous.env" >&2
      exit 1
    fi
    if ! (
      export EFHC_ENV_FILE="$managed_env"
      release_config "$active_identity" && start_existing_database_runtime && verify_https
    ); then
      printf '[EFHC] Previous configuration restored. Application health needs operator attention.\n' >&2
      exit 1
    fi
    rm -f -- "$pending"
    printf '[EFHC] Previous domain configuration restored.\n' >&2
  fi
  rm -rf -- "$scratch"
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"${compose[@]}" config --format json > "$scratch/current.json"
python3 "$script_dir/domain_config.py" "$scratch/current.json" "$app" "$api" \
  --stage "$managed_env" "$scratch/next.env"
export EFHC_ENV_FILE="$scratch/next.env"
release_config "$active_identity"
"${compose[@]}" config --format json > "$scratch/next.json"
python3 "$script_dir/domain_config.py" "$scratch/current.json" "$app" "$api" --validate "$scratch/next.json"

install -m 600 -- "$managed_env" "$scratch/previous.env"
printf '%s\n' "$scratch" > "$pending"
applying=true
mv -T -- "$scratch/next.env" "$managed_env"
export EFHC_ENV_FILE="$managed_env"
release_config "$active_identity"
start_existing_database_runtime
verify_https
tls=()
if [[ "$app" == *.localhost ]]; then
  tls=(--insecure)
fi
curl --fail --silent --show-error --max-time 20 "${tls[@]}" \
  --resolve "$app:443:127.0.0.1" "https://$app/api/tonconnect-manifest" |
  python3 -c 'import json, sys; sys.exit(json.load(sys.stdin).get("url") != "https://" + sys.argv[1])' "$app"
rm -f -- "$pending"
applying=false
printf '[EFHC] HTTPS and the TON Connect manifest verified for %s and %s.\n' "$app" "$api"
