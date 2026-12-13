#!/usr/bin/env bash
# Makeself startup only. The outer .run must be authenticated independently.
set -euo pipefail
umask 077
stage="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
case "${1:---inspect}" in
  --help) printf '%s\n' 'EFHC: --inspect | --check | --apply [--env-file FILE]. Сначала проверьте внешнюю подпись.'; exit 0 ;;
  --inspect|--check|--apply) ;;
  *) printf '%s\n' '[EFHC] Неизвестная команда.' >&2; exit 1 ;;
esac
shopt -s nullglob
packages=("$stage"/EFHC_Bot_v*.zip)
[[ ${#packages[@]} -eq 1 ]] || { echo '[EFHC] Требуется один канонический ZIP.' >&2; exit 1; }
package="${packages[0]}"
checksum="$package.sha256"
python3 "$stage/sfx_manifest.py" verify "$package" "$checksum" "$stage/SFX_MANIFEST.json"
scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT
python3 "$stage/release_package.py" verify "$package" "$checksum" --extract "$scratch/release" >/dev/null
cmp -s -- "$stage/release_package.py" "$scratch/release/scripts/release/release_package.py"
cmp -s -- "$stage/sfx_manifest.py" "$scratch/release/scripts/release/sfx_manifest.py"
"$scratch/release/scripts/release/sfx_entry.sh" "$package" "$checksum" "$@"
