#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"

[[ $# -le 1 && ( $# -eq 0 || "$1" == --initialize-backup-key ) ]] ||
  fail 'Usage: sudo install_server.sh [--initialize-backup-key]'
(( EUID == 0 )) || fail 'Run the server installer as root.'
source /etc/os-release
[[ "${ID:-}" == ubuntu && "${VERSION_ID:-}" == 24.04 ]] || fail 'Ubuntu 24.04 LTS is required.'
architecture="$(dpkg --print-architecture)"
[[ "$architecture" == amd64 || "$architecture" == arm64 ]] || fail 'A supported 64-bit Ubuntu architecture is required.'
command -v systemctl >/dev/null || fail 'The server must use systemd.'
[[ -d /run/systemd/system ]] || fail 'The systemd system instance is unavailable.'
prepare_release_home

if [[ $# -eq 1 ]]; then
  for pending in current shared/release.env shared/compose-project shared/initial-import.json update.state; do
    [[ ! -e "$release_home/$pending" && ! -L "$release_home/$pending" ]] ||
      fail 'Existing installation requires operator recovery, not first-install preparation.'
  done
  for directory in releases packages backups; do
    [[ -z "$(find "$release_home/$directory" -mindepth 1 -maxdepth 1 -print -quit)" ]] ||
      fail 'Existing release data requires operator recovery.'
  done
fi

key="$release_home/shared/backup.key"
if [[ -e "$key" || -L "$key" ]]; then
  check_private_file "$key"
  [[ "$(stat -c '%s' -- "$key")" -ge 32 ]] || fail 'Recovery key must contain at least 32 bytes.'
elif [[ $# -eq 1 ]]; then
  [[ ! -e "$release_home/current" && ! -L "$release_home/current" &&
     ! -e "$release_home/shared/release.env" && ! -L "$release_home/shared/release.env" ]] ||
    fail 'Restore the original backup key for an existing installation.'
fi

dependencies=(ca-certificates curl gnupg openssl python3)
missing=()
for package in "${dependencies[@]}"; do
  if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" != installed ]]; then
    missing+=("$package")
  fi
done
if (( ${#missing[@]} )); then
  apt-get update
  apt-get install -y --no-install-recommends "${missing[@]}"
fi

if command -v docker >/dev/null; then
  docker compose version >/dev/null || fail 'The installed Docker Engine requires its Compose plugin.'
else
  # Install the official repository after verifying its signing key.
  scratch="$(mktemp -d "$release_home/.install-host.XXXXXXXX")"
  trap 'rm -rf -- "$scratch"' EXIT
  curl --fail --silent --show-error --proto '=https' --retry 3 --max-time 60 \
    https://download.docker.com/linux/ubuntu/gpg --output "$scratch/docker.asc"
  install -d -m 700 "$scratch/gnupg"
  fingerprint="$(gpg --batch --homedir "$scratch/gnupg" --with-colons --show-keys "$scratch/docker.asc" |
    awk -F: '$1 == "pub" { primary=1; next } primary && $1 == "fpr" { print $10; primary=0 }')"
  [[ "$fingerprint" == 9DC858229FC7DD38854AE2D88D81803C0EBFCD88 ]] || fail 'Docker repository signing key mismatch.'
  cat > "$scratch/docker.sources" <<SOURCES
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: noble
Components: stable
Architectures: $architecture
Signed-By: /etc/apt/keyrings/docker.asc
SOURCES
  targets=(/etc/apt/keyrings/docker.asc /etc/apt/sources.list.d/docker.sources)
  for target in "${targets[@]}"; do
    if [[ -e "$target" || -L "$target" ]]; then
      [[ -f "$target" && ! -L "$target" ]] && cmp -s -- "$scratch/${target##*/}" "$target" ||
        fail 'An existing Docker apt configuration requires operator review.'
    fi
  done
  install -d -m 755 /etc/apt/keyrings
  for target in "${targets[@]}"; do
    [[ -e "$target" ]] || install -m 644 -- "$scratch/${target##*/}" "$target"
  done
  apt-get update
  apt-get install -y --no-install-recommends docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

if ! systemctl is-active --quiet docker.service || ! systemctl is-enabled --quiet docker.service; then
  systemctl enable --now docker.service
fi
docker --host unix:///var/run/docker.sock info >/dev/null || fail 'The local Docker Engine is unavailable.'
docker compose version
if [[ $# -eq 1 && ! -e "$key" ]]; then
  (set -o noclobber; openssl rand -hex 32 > "$key")
  printf '[EFHC] Backup key created in the protected release home. Store a separate owner copy.\n'
fi
printf '[EFHC] Ubuntu and Docker prerequisites verified.\n'

