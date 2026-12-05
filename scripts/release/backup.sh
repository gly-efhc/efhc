#!/usr/bin/env bash

setup_encryption() {
  backup_key="${EFHC_BACKUP_KEY_FILE:-$release_home/shared/backup.key}"
  check_private_file "$backup_key"
  backup_key="$(realpath -e -- "$backup_key")"
  [[ "$(stat -c '%s' -- "$backup_key")" -ge 32 ]] || fail 'Recovery key must contain at least 32 bytes.'
  export GNUPGHOME="$scratch/gnupg"
  mkdir -m 700 -- "$GNUPGHOME"
  gpg_command=(gpg --no-options --batch --quiet --pinentry-mode loopback --passphrase-file "$backup_key")
}

make_encrypted_backup() {
  # The runtime must be configured for the same version and database as the exact retained package.
  backup_stage="$scratch/backup"
  mkdir -m 700 -- "$backup_stage"
  setup_encryption
  local package_name
  package_name="$(basename -- "$active_package")"
  postgres pg_dump --format=custom --no-owner --no-acl > "$backup_stage/postgres.dump"
  postgres pg_restore --list < "$backup_stage/postgres.dump" >/dev/null
  install -m 600 -- "$env_file" "$backup_stage/release.env"
  install -m 600 -- "$active_package" "$backup_stage/$package_name"
  install -m 600 -- "$active_package.sha256" "$backup_stage/$package_name.sha256"
  (
    cd -- "$backup_stage"
    sha256sum postgres.dump release.env "$package_name" "$package_name.sha256" > MANIFEST.sha256
  )
  local artifact_name temporary
  artifact_name="efhc-recovery-$(date -u +%Y%m%dT%H%M%SZ)-${scratch##*.}.tar.gz.enc"
  temporary="$scratch/$artifact_name"
  tar -C "$backup_stage" -czf "$scratch/recovery.tar.gz" \
    MANIFEST.sha256 postgres.dump release.env "$package_name" "$package_name.sha256"
  "${gpg_command[@]}" --cipher-algo AES256 --compress-algo none --s2k-digest-algo SHA256 \
    --no-symkey-cache --symmetric --output "$temporary" "$scratch/recovery.tar.gz"
  "${gpg_command[@]}" --no-symkey-cache --decrypt "$temporary" | cmp -s -- "$scratch/recovery.tar.gz" -
  (cd -- "$scratch" && sha256sum "$artifact_name" > "$artifact_name.sha256")
  # Keep complete generations only. Publish the checksum first, then the encrypted artifact.
  install -m 600 -- "$temporary" "$release_home/backups/.$artifact_name"
  install -m 600 -- "$temporary.sha256" "$release_home/backups/$artifact_name.sha256"
  mv -- "$release_home/backups/.$artifact_name" "$release_home/backups/$artifact_name"
  backup_artifact="$release_home/backups/$artifact_name"
  rm -rf -- "$backup_stage" "$scratch/recovery.tar.gz"
  printf '[EFHC] Encrypted recovery backup verified: %s\n' "$backup_artifact"
}

retain_newest_backups() {
  local name
  local number=0
  while IFS= read -r name; do
    [[ "$name" =~ ^efhc-recovery-[0-9]{8}T[0-9]{6}Z-[a-zA-Z0-9]+\.tar\.gz\.enc$ ]] || continue
    [[ -f "$release_home/backups/$name.sha256" ]] || continue
    (( number += 1 ))
    if (( number > 10 )); then
      rm -- "$release_home/backups/$name" "$release_home/backups/$name.sha256"
    fi
  done < <(find "$release_home/backups" -maxdepth 1 -type f -printf '%f\n' | LC_ALL=C sort -r)
}
