#!/usr/bin/env bash
# Explicit separate OWNER-authorized setup; never called by SFX updates.
set -euo pipefail
umask 077
[[ ${EUID} -eq 0 && $# -eq 1 ]] || { echo 'Usage: sudo install_backup_drive.sh --prepare|--enable'; exit 2; }
script_dir="$(cd -- "$(dirname -- "$0")" && pwd -P)"
[[ "$script_dir" == "$(realpath -e /opt/efhc/current/scripts/release)" ]] || { echo 'Use active verified release.'; exit 2; }
home=/var/lib/efhc-drive
case "$1" in
  --prepare)
    id -u efhc-drive >/dev/null 2>&1 || useradd --system --user-group --home-dir "$home" --shell /usr/sbin/nologin efhc-drive
    [[ ! -L "$home" && "$(id -u efhc-drive)" != 0 && "$(id -gn efhc-drive)" == efhc-drive ]] || exit 1
    [[ "$(getent passwd efhc-drive | cut -d: -f6,7)" == "$home:/usr/sbin/nologin" ]] || exit 1
    install -d -m 755 -o root -g root "$home"
    for child in config state inbox; do
      [[ ! -L "$home/$child" ]] || exit 1
      install -d -m 700 -o efhc-drive -g efhc-drive "$home/$child"
    done
    [[ ! -L "$home/inbox/.spool.lock" ]] || exit 1
    if [[ ! -e "$home/inbox/.spool.lock" ]]; then
      install -m 600 -o efhc-drive -g efhc-drive /dev/null "$home/inbox/.spool.lock"
    fi
    [[ ! -L "$home/worker.key" ]] || exit 1
    if [[ ! -e "$home/worker.key" ]]; then
      (set -o noclobber; /usr/bin/python3 -c 'import secrets; print(secrets.token_hex(32))' > "$home/worker.key")
      chown efhc-drive:efhc-drive "$home/worker.key"
      chmod 600 "$home/worker.key"
    fi
    echo 'Prepared. Enter Google OAuth web client credentials from a private local SSH session:'
    echo "sudo -u efhc-drive /usr/bin/python3 /opt/efhc/current/scripts/release/backup_drive_daemon.py --configure"
    ;;
  --enable)
    [[ -f "$home/config/oauth-state.gpg" && ! -L "$home/config/oauth-state.gpg" ]] || { echo 'Encrypted OAuth configuration required.'; exit 1; }
    unit="$script_dir/systemd/efhc-backup-drive.service"
    target=/etc/systemd/system/efhc-backup-drive.service
    systemd-analyze verify "$unit"
    if [[ -e "$target" || -L "$target" ]]; then
      [[ -f "$target" && ! -L "$target" && -O "$target" ]] && cmp -s "$unit" "$target" || { echo 'Existing worker unit requires operator review.'; exit 1; }
    else
      install -m 644 -o root -g root "$unit" "$target"
    fi
    systemctl daemon-reload
    systemctl enable --now efhc-backup-drive.service
    systemctl is-active efhc-backup-drive.service
    [[ ! -L /etc/efhc-drive-enabled ]] || exit 1
    install -m 600 -o root -g root /dev/null /etc/efhc-drive-enabled
    ;;
  *) exit 2 ;;
esac
