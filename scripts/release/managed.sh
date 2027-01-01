#!/usr/bin/env bash

prepare_release_home() {
  local requested="${EFHC_RELEASE_HOME:-/opt/efhc}"
  mkdir -p -m 700 -- "$requested"
  release_home="$(realpath -e -- "$requested")"
  [[ ! -L "$requested" && -O "$release_home" ]] || fail 'Release home must be operator-controlled.'
  local mode
  mode="$(stat -c '%a' -- "$release_home")"
  (( (8#$mode & 8#022) == 0 )) || fail 'Release home must not be group/world writable.'
  umask 077
  for directory in releases packages backups shared; do
    mkdir -p -m 700 -- "$release_home/$directory"
    [[ ! -L "$release_home/$directory" && -O "$release_home/$directory" ]] || fail 'Invalid managed release directory.'
    mode="$(stat -c '%a' -- "$release_home/$directory")"
    (( (8#$mode & 8#077) == 0 )) || fail 'Managed directories must have owner-only permissions.'
  done
  lock_file="$release_home/update.lock"
  [[ ! -L "$lock_file" ]] || fail 'Invalid release lock.'
  exec {release_lock}>"$lock_file"
  flock -n "$release_lock" || fail 'Another release or backup operation is running.'
}

use_project() {
  local binding="$release_home/shared/compose-project"
  local requested="${COMPOSE_PROJECT_NAME:-}"
  if [[ -e "$binding" || -L "$binding" ]]; then
    check_private_file "$binding"
    project="$(cat -- "$binding")"
    [[ -z "$requested" || "$requested" == "$project" ]] || fail 'Compose project differs from the managed installation.'
  else
    [[ "$1" == new ]] || fail 'Managed Compose project binding is missing.'
    project="${requested:-efhc}"
  fi
  [[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || fail 'Invalid Compose project name.'
  export COMPOSE_PROJECT_NAME="$project"
}

save_project() {
  (set -o noclobber; printf '%s\n' "$project" > "$release_home/shared/compose-project")
}

snapshot_release() {
  local name
  name="$(basename -- "$package")"
  [[ "$name" =~ ^EFHC_Bot_v[0-9]+_[0-9]+(_[0-9]+(_0[0-9]{3})?)?\.zip$ ]] || fail 'Unexpected release ZIP name.'
  [[ -f "$package" && -f "$checksum" ]] || fail 'Missing release ZIP or checksum.'
  [[ "$(stat -c '%s' -- "$package")" -le 536870912 && "$(stat -c '%s' -- "$checksum")" -le 256 ]] ||
    fail 'Release package exceeds size limit.'
  install -m 600 -- "$package" "$scratch/$name"
  install -m 600 -- "$checksum" "$scratch/$name.sha256"
  package="$scratch/$name"
  checksum="$package.sha256"
}

retained_package() {
  local candidate="$1"
  local checksum="$2"
  local name
  name="$(basename -- "$candidate")"
  [[ "$name" =~ ^EFHC_Bot_v[0-9]+_[0-9]+(_[0-9]+(_0[0-9]{3})?)?\.zip$ ]] || fail 'Unexpected release ZIP name.'
  retained="$release_home/packages/$name"
  if [[ -e "$retained" ]]; then
    cmp -s -- "$retained" "$candidate" && cmp -s -- "$retained.sha256" "$checksum" ||
      fail 'This release version already has a different retained package.'
  else
    install -m 600 -- "$candidate" "$retained"
    install -m 600 -- "$checksum" "$retained.sha256"
  fi
}

active_release() {
  [[ -L "$release_home/current" ]] || fail 'There is no active managed release.'
  active="$(realpath -e -- "$release_home/current")"
  [[ "$active" == "$release_home/releases/"* && -d "$active" ]] || fail 'Active release is outside the release directory.'
  active_version="$(tr -d '\r\n' < "$active/VERSION")"
  active_release_id="$(python3 "$script_dir/release_package.py" installed-identity "$active")"
  [[ "$active" == "$release_home/releases/$active_release_id" ]] || fail 'Active release path differs from signed identity.'
  active_package="$release_home/packages/EFHC_Bot_v${active_release_id//./_}.zip"
  active_identity="$(python3 "$script_dir/release_package.py" verify "$active_package" "$active_package.sha256")"
  [[ "$(python3 "$script_dir/release_package.py" identity "$active_package" "$active_package.sha256")" == "$active_release_id" ]] ||
    fail 'Retained package identity differs from active release.'
}

use_managed_env() {
  export EFHC_ENV_FILE="$release_home/shared/release.env"
}

activate_release() {
  local target="$1"
  local pending_link
  pending_link="$(mktemp -d "$release_home/.activation.XXXXXXXX")"
  ln -s -- "$target" "$pending_link/link"
  mv -T -- "$pending_link/link" "$release_home/current"
  rmdir -- "$pending_link"
}

verify_https() {
  local hosts
  mapfile -t hosts < <("${compose[@]}" config --format json | python3 -c '
import json
import sys

env = json.load(sys.stdin)["services"]["proxy"]["environment"]
print(env["API_DOMAIN"])
print(env["APP_DOMAIN"])
')
  [[ ${#hosts[@]} == 2 ]] || fail 'Could not load both release hostnames.'
  local host
  for host in "${hosts[@]}"; do
    [[ "$host" =~ ^[A-Za-z0-9.-]+$ ]] || fail 'Invalid HTTPS hostname.'
    local tls=()
    if [[ "$host" == *.localhost ]]; then
      tls=(--insecure)
    fi
    curl --fail --silent --show-error --max-time 15 --retry 5 --retry-connrefused \
      "${tls[@]}" --resolve "$host:443:127.0.0.1" "https://$host/api/health" |
      python3 -c 'import json, sys; sys.exit(json.load(sys.stdin) != {"status": "ok"})' || return
  done
}
