#!/usr/bin/env bash
# PUBLIC Portable Runtime proof: actual isolated PG19, no app or providers.
set -euo pipefail
umask 077
[[ "${GITHUB_ACTIONS:-}" == true && -n "${RUNNER_TEMP:-}" ]] || exit 1
source_project=efhc-portable-backup-drill
target_project=efhc-portable-import-target
root="$(realpath -e "$RUNNER_TEMP/efhc-backup-drill/current")"
[[ "$root" == "$RUNNER_TEMP"/efhc-backup-drill/releases/* ]] || exit 1
cd "$root"
source scripts/release/runtime.sh
source scripts/release/database_import_stage.sh
identity="$GITHUB_SHA"
export COMPOSE_PROJECT_NAME="$source_project"
export EFHC_ENV_FILE="$COMPOSE_ENV_FILE"
release_config "$identity"
scratch="$(mktemp -d "$RUNNER_TEMP/efhc-import-fixture.XXXXXXXX")"
target_started=false
cleanup_fixture() {
  local status=$?
  trap - EXIT
  if "$target_started" && ! "${compose[@]}" down --volumes --remove-orphans; then
    status=1
  fi
  rm -rf -- "$scratch"
  exit "$status"
}
trap cleanup_fixture EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# Source is the already seeded isolated primary from the restore drill.
for service in backend scheduler frontend proxy; do
  [[ -z "$("${compose[@]}" ps --status running -q "$service")" ]] ||
    fail 'Unexpected app service in import fixture.'
done
postgres psql --no-psqlrc -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO efhc_core.users (global_id, username)
VALUES (88, 'portable_import_fixture')
ON CONFLICT (global_id) DO NOTHING;
INSERT INTO efhc_admin.admin_whitelist (global_id, is_active)
VALUES (88, true)
ON CONFLICT (global_id) DO UPDATE SET is_active = true;
INSERT INTO efhc_admin.admin_role (admin_id, role)
SELECT w.id, e.enumlabel::text::efhc_admin.enum_admin_role
FROM efhc_admin.admin_whitelist w CROSS JOIN pg_enum e
WHERE w.global_id = 88
  AND e.enumtypid = 'efhc_admin.enum_admin_role'::regtype
  AND lower(e.enumlabel) = 'superadmin'
ON CONFLICT (admin_id, role) DO NOTHING;
UPDATE efhc_core.bank_balance SET balance = 4999999.12345678
WHERE key = 'EFHC_MAIN';
DELETE FROM efhc_core.app_settings
WHERE key = 'scheduler.ton_reconcile_tick_counter';
INSERT INTO efhc_core.app_settings (key, value)
VALUES ('import_fixture_history', 'preserve')
ON CONFLICT (key) DO UPDATE SET value = excluded.value;
SELECT setval('efhc_core.users_global_id_seq', 1000, true);
SQL
capture_database_import_fingerprint "$scratch/source.digest" \
  "${compose[@]}" run --rm --no-deps -T --entrypoint python migrate \
  -m app.release.initial_import_validation
[[ "$(cat "$scratch/source.digest")" =~ ^[0-9a-f]{64}$ ]] ||
  fail 'Invalid source fingerprint.'
mkdir -m 700 "$scratch/payload" "$scratch/gnupg"
postgres pg_dump --format=custom --no-owner --no-acl > "$scratch/payload/postgres.dump"
python3 - "$scratch/payload" <<'PY'
from pathlib import Path
import json
import sys
directory = Path(sys.argv[1])
# PUBLIC technical VERSION is not SFX SemVer; the explicitly selected fixture
# version exercises the compatibility contract without modifying public VERSION.
metadata = {
    "format": "EFHC_DB_BACKUP", "version": "1.0.2",
    "database_major": 19, "created_at": "2026-12-31T23:00:00+00:00",
    "source_backup_id": "efhc-recovery-20261231T230000Z-fixture.tar.gz.enc",
}
(directory / "metadata.json").write_text(
    json.dumps(metadata, sort_keys=True) + "\n", encoding="utf-8"
)
PY
(
  cd "$scratch/payload"
  sha256sum postgres.dump metadata.json > MANIFEST.sha256
  tar -czf "$scratch/source.tar.gz" postgres.dump metadata.json MANIFEST.sha256
)
gpg=(gpg --no-options --homedir "$scratch/gnupg" --batch --quiet
     --pinentry-mode loopback --passphrase-file "$EFHC_BACKUP_KEY_FILE"
     --no-symkey-cache)
"${gpg[@]}" --cipher-algo AES256 --compress-algo none --s2k-digest-algo SHA256 \
  --symmetric --output "$scratch/source.tar.gz.enc" "$scratch/source.tar.gz"
"${gpg[@]}" --decrypt --output "$scratch/validated.tar.gz" "$scratch/source.tar.gz.enc"
cmp "$scratch/source.tar.gz" "$scratch/validated.tar.gz"
python3 scripts/release/database_import_bundle.py extract \
  "$scratch/validated.tar.gz" "$scratch/validated" \
  --expected-version 1.0.2 --database-major 19 --limit 268435456
cmp "$scratch/payload/postgres.dump" "$scratch/validated/postgres.dump"
if python3 scripts/release/database_import_bundle.py extract \
  "$scratch/validated.tar.gz" "$scratch/wrong-version" \
  --expected-version 1.0.1 --database-major 19 --limit 268435456; then
  fail 'Wrong version accepted.'
fi
test ! -e "$scratch/wrong-version"
python3 - "$scratch/source.tar.gz.enc" "$scratch/tampered.enc" <<'PY'
from pathlib import Path
import sys
data = bytearray(Path(sys.argv[1]).read_bytes())
data[len(data) // 2] ^= 1
Path(sys.argv[2]).write_bytes(data)
PY
if "${gpg[@]}" --decrypt --output "$scratch/tampered.tar.gz" "$scratch/tampered.enc"; then
  fail 'Tampered ciphertext accepted.'
fi
stage_database_import "$scratch/validated/postgres.dump" \
  "$scratch/verified.dump" "$scratch/verified.digest" --public-fixture-diagnostic
cmp "$scratch/source.digest" "$scratch/verified.digest"
test -s "$scratch/verified.dump"
# A physically valid custom dump with an extra schema object must fail the
# signed reference comparison, not merely an outer envelope check.
postgres psql --no-psqlrc -v ON_ERROR_STOP=1 \
  -c 'CREATE TABLE public.efhc_import_extra (id integer)'
postgres pg_dump --format=custom --no-owner --no-acl > "$scratch/extra.dump"
postgres psql --no-psqlrc -v ON_ERROR_STOP=1 \
  -c 'DROP TABLE public.efhc_import_extra'
set +e
stage_database_import "$scratch/extra.dump" \
  "$scratch/extra-verified.dump" "$scratch/extra.digest" \
  > "$scratch/extra.log" 2>&1
result=$?
set -e
[[ "$result" != 0 ]] || fail 'Extra schema object accepted.'
grep -Fx '[EFHC] Imported schema differs from signed migration contract.' "$scratch/extra.log"
test ! -e "$scratch/extra-verified.dump"
test -z "$(docker ps -aq --filter name=efhc-import-)"
test -z "$(docker volume ls -q --filter name=efhc-import-)"
test -z "$(docker network ls -q --filter name=efhc-import-)"
# Target has new credentials and settings, not restored old configuration.
python3 - "$COMPOSE_ENV_FILE" "$scratch/target.env" <<'PY'
import secrets
from pathlib import Path
import sys
original = Path(sys.argv[1]).read_text().splitlines()
target = Path(sys.argv[2])
identity = "efhc_import_target"
password = secrets.token_hex(24)
values = {
    "EFHC_ENV_FILE": str(target),
    "POSTGRES_DB": identity, "POSTGRES_USER": identity,
    "POSTGRES_PASSWORD": password,
    "DATABASE_URL": f"postgresql+asyncpg://{identity}:{password}@db:5432/{identity}",
    "SYNC_DATABASE_URL": f"postgresql://{identity}:{password}@db:5432/{identity}",
    "SECRET_KEY": secrets.token_hex(24), "CRON_SECRET": secrets.token_hex(24),
    "TELEGRAM_WEBHOOK_SECRET": secrets.token_hex(24),
    "APP_DOMAIN": "import-new.localhost", "API_DOMAIN": "import-api-new.localhost",
}
target.write_text("".join(
    f"{line.split('=', 1)[0]}={values[line.split('=', 1)[0]]}\n"
    if line.split("=", 1)[0] in values else line + "\n"
    for line in original
))
PY
python3 -c 'import secrets; print(secrets.token_hex(32))' > "$scratch/target-backup.key"
target_key_hash="$(sha256sum "$scratch/target-backup.key")"
target_hash="$(sha256sum "$scratch/target.env")"
source_hash="$(sha256sum "$COMPOSE_ENV_FILE")"
old_key_hash="$(sha256sum "$EFHC_BACKUP_KEY_FILE")"
export COMPOSE_PROJECT_NAME="$target_project"
export EFHC_ENV_FILE="$scratch/target.env"
release_config "$identity"
[[ -z "$(database_volumes)" ]] || fail 'Destination fixture is not new.'
target_started=true
# Same function as the first-install importer; no migrate bootstrap.
restore_database_import_target "$scratch/verified.dump" \
  "$scratch/verified.digest" "$scratch/destination.digest"
cmp "$scratch/source.digest" "$scratch/destination.digest"
test "$(sha256sum "$scratch/target.env")" = "$target_hash"
test "$(sha256sum "$scratch/target-backup.key")" = "$target_key_hash"
test "$(sha256sum "$COMPOSE_ENV_FILE")" = "$source_hash"
test "$(sha256sum "$EFHC_BACKUP_KEY_FILE")" = "$old_key_hash"
postgres psql --no-psqlrc -v ON_ERROR_STOP=1 -Atc \
  "SELECT balance FROM efhc_core.bank_balance WHERE key='EFHC_MAIN'" |
  grep -Fx '4999999.12345678'
postgres psql --no-psqlrc -v ON_ERROR_STOP=1 -Atc \
  "SELECT value FROM efhc_core.app_settings WHERE key='import_fixture_history'" |
  grep -Fx preserve
postgres psql --no-psqlrc -v ON_ERROR_STOP=1 -Atc \
  "SELECT count(*) FROM efhc_core.app_settings WHERE key='scheduler.ton_reconcile_tick_counter'" |
  grep -Fx 0
[[ -z "$("${compose[@]}" ps -aq backend scheduler frontend proxy migrate)" ]] ||
  fail 'Import started ordinary services or bootstrap.'
docker volume inspect "${source_project}_efhc_postgres_data" >/dev/null
docker volume inspect "${target_project}_efhc_postgres_data" >/dev/null
"${compose[@]}" down --volumes --remove-orphans
target_started=false
# Independently prove the original disposable source stayed unmodified.
export COMPOSE_PROJECT_NAME="$source_project"
export EFHC_ENV_FILE="$COMPOSE_ENV_FILE"
release_config "$identity"
capture_database_import_fingerprint "$scratch/source-after.digest" \
  "${compose[@]}" run --rm --no-deps -T --entrypoint python migrate \
  -m app.release.initial_import_validation
cmp "$scratch/source.digest" "$scratch/source-after.digest"
printf 'PORTABLE_DB_IMPORT_PASS source=%s isolated=true tamper_rejected=true no_bootstrap=true\n' "$identity"
