#!/usr/bin/env bash
# Derive host credentials from exactly one managed backend; never trust request data.
set -euo pipefail
umask 077
script_dir="$(cd -- "$(dirname -- "$0")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
[[ $# -eq 0 ]] || fail 'Usage: run_backup_broker.sh'
(( EUID == 0 )) || fail 'Backup broker requires root.'
export EFHC_RELEASE_HOME=/opt/efhc
prepare_release_home
active_release
[[ "$(realpath -e -- "$active/scripts/release")" == "$script_dir" ]] ||
  fail 'Use the active verified release.'
use_project existing
use_managed_env
root="$active"
cd -- "$root"
release_config "$active_identity"
mapfile -t ids < <("${compose[@]}" ps --quiet backend)
[[ ${#ids[@]} -eq 1 && "${ids[0]}" =~ ^[0-9a-f]{12,64}$ ]] ||
  fail 'Exactly one managed backend is required.'
read -r container pid running label_project label_service user < <(
  docker inspect --format \
    '{{.Id}} {{.State.Pid}} {{.State.Running}} {{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.service"}} {{.Config.User}}' \
    "${ids[0]}"
)
[[ "$container" =~ ^[0-9a-f]{64}$ && "$container" == "${ids[0]}"* &&
   "$pid" =~ ^[1-9][0-9]*$ &&
   "$running" == true && "$label_project" == "$project" &&
   "$label_service" == backend && "$user" == efhc ]] ||
  fail 'Backend identity unavailable.'
uid="$(awk '/^Uid:/ { print $3 }' "/proc/$pid/status")"
gid="$(awk '/^Gid:/ { print $3 }' "/proc/$pid/status")"
[[ "$uid" =~ ^[1-9][0-9]*$ && "$gid" =~ ^[1-9][0-9]*$ ]] ||
  fail 'Backend mapped credentials unavailable.'
grep -Eq "(^|/)(docker-)?$container(\.scope)?(/|$)" "/proc/$pid/cgroup" ||
  fail 'Backend cgroup unavailable.'
flock -u "$release_lock"
exec {release_lock}>&-
exec /usr/bin/python3 "$script_dir/backup_broker.py" \
  --project "$project" --peer-uid "$uid" --peer-gid "$gid" \
  --container-id "$container" --backend-pid "$pid"
