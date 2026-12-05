#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"

[[ $# -eq 1 && "$1" == --apply ]] || fail 'Usage: set_telegram_webhook.sh --apply'
prepare_release_home
active_release
use_project existing
use_managed_env
root="$active"
cd -- "$root"
release_config "$active_identity"
pending="$release_home/shared/domain-change.pending"
[[ ! -e "$pending" && ! -L "$pending" ]] || fail 'Complete domain recovery before updating Telegram.'
"${compose[@]}" config --format json | python3 "$script_dir/telegram_webhook.py"
