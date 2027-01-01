#!/usr/bin/env bash
# Entry point for an externally authenticated release payload.
# This is not a substitute for verification of the outer SFX signature.
set -euo pipefail
umask 077

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"

usage() {
  cat <<'HELP'
EFHC — управление проверенной поставкой
  sfx_entry.sh RELEASE.zip RELEASE.zip.sha256 --inspect
  sfx_entry.sh RELEASE.zip RELEASE.zip.sha256 --check
  sfx_entry.sh RELEASE.zip RELEASE.zip.sha256 --apply --env-file FILE
  sfx_entry.sh RELEASE.zip RELEASE.zip.sha256 --apply
Первый запуск требует защищённого ENV и открывает защищённую HTTPS-настройку.
Обновление сохраняет действующий ENV и не открывает импорт базы.
Перед запуском внешнего .run обязательно проверьте подпись доверенным ключом.
HELP
}
if [[ $# -eq 1 && "$1" == --help ]]; then usage; exit 0; fi
[[ $# -ge 2 ]] || { usage >&2; exit 1; }
package="$(realpath -e -- "$1")"
checksum="$(realpath -e -- "$2")"
shift 2
action="${1:---inspect}"
if (( $# )); then shift; fi
case "$action" in
  --inspect|--check) [[ $# -eq 0 ]] || fail 'Лишние аргументы проверки.' ;;
  --apply) [[ $# -eq 0 || ( $# -eq 2 && "$1" == --env-file ) ]] || fail 'Некорректные аргументы установки.' ;;
  *) fail 'Неизвестная команда SFX.' ;;
esac

identity="$(python3 "$script_dir/release_package.py" verify "$package" "$checksum")"
name="$(basename -- "$package")"
target_release_id="$(python3 "$script_dir/release_package.py" identity "$package" "$checksum")"
if [[ "$action" == --inspect ]]; then
  printf '[EFHC] Внутренний пакет проверен: %s (%s). Сервер не изменён.\n' "$target_release_id" "$identity"
  exit 0
fi

if [[ "$action" == --check ]]; then
  requested="${EFHC_RELEASE_HOME:-/opt/efhc}"
  [[ -d "$requested" && ! -L "$requested" && -O "$requested" ]] || fail 'Установка EFHC отсутствует или недоступна.'
  release_home="$(realpath -e -- "$requested")"
  check_private_file "$release_home/update.lock"
  exec {release_lock}<"$release_home/update.lock"
  flock -sn "$release_lock" || fail 'Выполняется операция обслуживания.'
  active_release
  state="$release_home/update.state"
  [[ ! -L "$state" ]] || fail 'Некорректное состояние обновления.'
  if [[ -f "$state" ]]; then
    check_private_file "$state"
    case "$(head -n 1 -- "$state")" in
      SUCCESS|FAILED_BEFORE_COMMIT|ROLLED_BACK) ;;
      *) fail 'Незавершённая операция требует восстановления оператором.' ;;
    esac
  fi
  if [[ "$target_release_id" == "$active_release_id" ]]; then
    [[ "$identity" == "$active_identity" ]] && cmp -s -- "$package" "$active_package" &&
      cmp -s -- "$checksum" "$active_package.sha256" || fail 'Та же VERSION содержит другой пакет.'
    printf '[EFHC] IDEMPOTENT_NOOP: %s уже установлена.\n' "$active_release_id"
  else
    python3 "$script_dir/release_package.py" update "$package" "$checksum" --current "$active" --previous-package "$active_package" --previous-checksum "$active_package.sha256" >/dev/null
    printf '[EFHC] COMPATIBLE: %s -> %s. Изменений нет.\n' "$active_release_id" "$target_release_id"
  fi
  exit 0
fi

# The existing managed release lock owns every mutation. Release it only
# before handing control to the canonical engine, which acquires it itself
# and revalidates the active state and a private snapshot of the package.
if (( $# )); then
  check_private_file "$2"
  configuration="$(realpath -e -- "$2")"
  profile="$(python3 "$script_dir/deployment_preflight.py" --profile "$configuration")"
  if [[ "$profile" == production ]]; then
    (( EUID == 0 )) || fail 'Для первой установки на VPS требуются права root.'
  fi
  python3 "$script_dir/host_preflight.py" "$package" "${EFHC_RELEASE_HOME:-/opt/efhc}" "$profile" install
else
  [[ -L "${EFHC_RELEASE_HOME:-/opt/efhc}/current" ]] || fail 'Для первой установки необходим --env-file с защищённой конфигурацией.'
fi
prepare_release_home
if [[ ! -e "$release_home/current" && ! -L "$release_home/current" ]]; then
  [[ $# -eq 2 ]] || fail 'First installation requires --env-file with an owner-only configuration.'
  for pending in shared/release.env shared/compose-project shared/initial-import.json update.state; do
    [[ ! -e "$release_home/$pending" && ! -L "$release_home/$pending" ]] ||
      fail 'Обнаружена незавершённая установка; требуется восстановление оператором.'
  done
  for directory in releases packages backups; do
    [[ -z "$(find "$release_home/$directory" -mindepth 1 -maxdepth 1 -print -quit)" ]] ||
      fail 'Обнаружены данные прежней установки; чистая установка запрещена.'
  done
  flock -u "$release_lock"
  exec {release_lock}>&-
  if [[ "$profile" == production ]]; then
    # The canonical host engine obtains the same release lock. Its new-install
    # guard and install_release.sh independently recheck state after handoff.
    [[ "$release_home" == /opt/efhc ]] ||
      fail 'Первичная HTTPS-настройка требует стандартного /opt/efhc.'
    "$script_dir/install_server.sh" --initialize-backup-key
    check_private_file "$release_home/shared/backup.key"
    # No working app starts until the OWNER makes one authenticated choice.
    # The signed launcher's dedicated descriptor is optional; otherwise
    # the portal requires the protected controlling terminal.
    setup_args=()
    if [[ -n "${EFHC_SETUP_OWNER_CONSOLE_FD:-}" ]]; then
      [[ "$EFHC_SETUP_OWNER_CONSOLE_FD" =~ ^[0-9]+$ ]] ||
        fail 'Некорректный защищённый канал OWNER.'
      setup_args+=(--operator-console-fd "$EFHC_SETUP_OWNER_CONSOLE_FD")
    fi
    exec python3 "$script_dir/initial_setup_portal.py" \
      "$package" "$checksum" "$configuration" --mobile-https-setup \
      "${setup_args[@]}"
  else
    # Only the validated isolated .localhost fixture uses a preprepared runner.
    command -v docker >/dev/null || fail 'Docker отсутствует на изолированном стенде.'
    docker compose version >/dev/null || fail 'Docker Compose отсутствует.'
    check_private_file "${EFHC_BACKUP_KEY_FILE:-$release_home/shared/backup.key}"
  fi
  exec "$script_dir/install_release.sh" "$package" "$checksum" "$configuration"
fi

[[ $# -eq 0 ]] || fail 'При обновлении действующий ENV сохраняется; --env-file запрещён.'
active_release
state="$release_home/update.state"
[[ ! -L "$state" ]] || fail 'Некорректное состояние обновления.'
if [[ -f "$state" ]]; then
  case "$(head -n 1 -- "$state")" in
    SUCCESS|FAILED_BEFORE_COMMIT|ROLLED_BACK) ;;
    *) fail 'Незавершённая операция требует восстановления оператором.' ;;
  esac
fi
if [[ "$target_release_id" == "$active_release_id" ]]; then
  [[ "$identity" == "$active_identity" ]] && cmp -s -- "$package" "$active_package" &&
    cmp -s -- "$checksum" "$active_package.sha256" || fail 'Та же VERSION содержит другой пакет.'
  printf '[EFHC] IDEMPOTENT_NOOP: %s уже установлена.\n' "$active_release_id"
  exit 0
fi
# Do not touch update.state for a stale or non-sequential candidate.
python3 "$script_dir/release_package.py" update "$package" "$checksum" --current "$active" \
  --previous-package "$active_package" --previous-checksum "$active_package.sha256" >/dev/null
check_private_file "$release_home/shared/release.env"
profile="$(python3 "$script_dir/deployment_preflight.py" --profile "$release_home/shared/release.env")"
# Enforce the prior-backup rule here as well: a legacy installed update
# engine cannot know this new rule. The candidate is the signed wrapper.
use_project existing
use_managed_env
root="$active"
cd -- "$root"
release_config "$active_identity"
if [[ "$profile" == production ]]; then
  image_bytes="$(docker image inspect --format '{{.Size}}' "efhc-backend:$active_identity" "efhc-frontend:$active_identity" | python3 -c 'import sys; print(sum(int(line) for line in sys.stdin))')"
  database_bytes="$(postgres psql --no-psqlrc -v ON_ERROR_STOP=1 -Atc 'SELECT pg_database_size(current_database())')"
  [[ "$database_bytes" =~ ^[0-9]+$ && "$image_bytes" =~ ^[0-9]+$ ]] || fail 'Не удалось определить ресурсы активного релиза.'
  backup_bytes=$(( 2 * database_bytes + 2 * $(stat -c '%s' -- "$active_package") ))
  python3 "$script_dir/host_preflight.py" "$package" "$release_home" "$profile" update --image-bytes "$image_bytes" --backup-bytes "$backup_bytes"
else
  python3 "$script_dir/host_preflight.py" "$package" "$release_home" "$profile" update
fi
source "$script_dir/backup.sh"
require_verified_backup
policy="$(python3 "$script_dir/release_package.py" policy "$package" "$checksum")"
engine="$active/scripts/release/update.sh"
candidate_engine=false
if [[ "$policy" == ADDITIVE_APPROVED_TABLES || "$target_release_id" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.0[0-9]{3}$ ]]; then
  # Legacy engines cannot verify numbered identities or the expanded database contract.
  # The compatibility check above has validated the signed candidate and predecessor.
  # Only the independently verified extracted candidate may own this transition.
  candidate_engine=true
  signed_engine="$(mktemp -d "$release_home/.signed-engine.XXXXXXXX")"
  trap 'rm -rf -- "$signed_engine"' EXIT
  install -m 600 -- "$package" "$signed_engine/$name"
  install -m 600 -- "$checksum" "$signed_engine/$name.sha256"
  package="$signed_engine/$name"
  checksum="$package.sha256"
  [[ "$(python3 "$script_dir/release_package.py" verify "$package" "$checksum" --extract "$signed_engine/release")" == "$identity" ]] ||
    fail 'Signed candidate engine source differs from the verified package.'
  engine="$signed_engine/release/scripts/release/update.sh"
fi
[[ -f "$engine" && -x "$engine" && ! -L "$engine" ]] || fail 'Штатный механизм обновления недоступен.'
flock -u "$release_lock"
exec {release_lock}>&-
# The chosen verified engine owns the update and all commit semantics.
# Only after it succeeds may the newly activated signed release provision
# the backup broker. No broker process is started under the update lock.
if [[ "$profile" != production || "$release_home" != /opt/efhc ]]; then
  if "$candidate_engine"; then
    "$engine" --commit "$package" "$checksum"
    exit 0
  fi
  exec "$engine" --commit "$package" "$checksum"
fi
"$engine" --commit "$package" "$checksum"
new_active="$(realpath -e -- "$release_home/current")"
if [[ "$new_active" != "$release_home/releases/$target_release_id" ]] ||
   ! bash "$new_active/scripts/release/install_backup_broker.sh" --enable; then
  printf '[EFHC] Обновление выполнено; служба/таймер бэкапа недоступны.\n' >&2
fi

