#!/usr/bin/env bash
set -euo pipefail
umask 077

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$root"

# shellcheck source=scripts/release/runtime.sh
source "$root/scripts/release/runtime.sh"
[[ $# -eq 0 ]] || fail 'Configure the first start through the release environment.'
release_config
existing="$(database_volumes)"
[[ -z "$existing" ]] || fail 'An existing database requires the verified update or recovery procedure.'

"${compose[@]}" up --build --detach --wait --wait-timeout 240
verify_runtime
printf '[EFHC] First start healthy for %s (%s)\n' "$version" "$source_commit"
