#!/usr/bin/env bash
# Source under install_release's shared lock. No application service starts.
# The returned dump is generated from an isolated validated database.
# Application logging is intentionally stdout (logging_core). Keep diagnostics,
# but accept only a single explicit digest marker after a successful validator.
capture_database_import_fingerprint() {
  local fingerprint="$1" report
  shift
  local -a markers
  report="$(mktemp "$scratch/.digest.XXXXXXXX")"
  if ! "$@" > "$report"; then
    sed '/^EFHC_IMPORT_DIGEST=/d' "$report" >&2
    rm -f -- "$report"
    fail 'Database fingerprint validator exited unsuccessfully.'
  fi
  sed '/^EFHC_IMPORT_DIGEST=/d' "$report" >&2
  mapfile -t markers < <(grep '^EFHC_IMPORT_DIGEST=' "$report" || true)
  rm -f -- "$report"
  [[ "${#markers[@]}" == 1 ]] || fail 'Expected exactly one database fingerprint.'
  [[ "${markers[0]}" =~ ^EFHC_IMPORT_DIGEST=[0-9a-f]{64}$ ]] ||
    fail 'Invalid database fingerprint marker.'
  printf '%s\n' "${markers[0]#EFHC_IMPORT_DIGEST=}" > "$fingerprint"
}

# Only the PUBLIC disposable fixture may display a bounded schema diff.
# Production archives never enter this diagnostic. The strict cmp below
# remains authoritative, including for all negative fixture cases.
show_database_import_fixture_difference() {
  local scope="$1" fixture_project="$2" reference="$3" restored="$4"
  [[ "$scope" == --public-fixture-diagnostic &&
     "${GITHUB_ACTIONS:-}" == true &&
     "$fixture_project" == efhc-portable-backup-drill &&
     "$root" == "${RUNNER_TEMP:-/invalid}"/efhc-backup-drill/releases/* &&
     "$scratch" == "${RUNNER_TEMP:-/invalid}"/efhc-import-fixture.* ]] ||
    return 0
  python3 - "$reference" "$restored" <<'PY' || \
    printf '[EFHC] Disposable schema diagnostic unavailable.\n' >&2
from collections import Counter
from difflib import unified_diff
from itertools import islice
from pathlib import Path
import re
import sys

paths = [Path(arg) for arg in sys.argv[1:]]
sizes = [path.stat().st_size for path in paths]
print(f"PUBLIC_SCHEMA_DIAG sizes={sizes}", file=sys.stderr)
if max(sizes) > 2 * 1024 * 1024:
    print("PUBLIC_SCHEMA_DIAG too large for bounded diff", file=sys.stderr)
    raise SystemExit(0)
reference, restored = [
    path.read_text(encoding="utf-8").splitlines() for path in paths
]
left, right = Counter(reference), Counter(restored)
print(
    f"PUBLIC_SCHEMA_DIAG lines={[len(reference), len(restored)]} "
    f"same_line_multiset={left == right}",
    file=sys.stderr,
)


def safe(line):
    # Fixture-only DDL, not application rows. Also suppress potential
    # connection strings and long token-like values from diagnostics.
    line = re.sub(
        r"(?:postgresql|postgres|https?)://[^\s'\"<>]+",
        "[redacted-url]", line, flags=re.IGNORECASE,
    )
    line = re.sub(r"(?<!\w)[A-Za-z0-9_-]{32,}(?!\w)",
                  "[redacted-token-like]", line)
    return line[:320]


for label, counter in (("only_reference", left - right),
                       ("only_restored", right - left)):
    print(f"PUBLIC_SCHEMA_DIAG {label}={sum(counter.values())}",
          file=sys.stderr)
    for line, count in islice(sorted(counter.items()), 12):
        print(f"  {count} {safe(line)}", file=sys.stderr)
for line in islice(
    unified_diff(reference, restored,
                 fromfile="signed-reference", tofile="restored-fixture",
                 n=2, lineterm=""),
    96,
):
    print(safe(line), file=sys.stderr)
print("PUBLIC_SCHEMA_DIAG bounded end", file=sys.stderr)
PY
}

stage_database_import() (
  set -euo pipefail
  umask 077
  local input="$1" output="$2" fingerprint="$3"
  local source_project="$project"
  local stage_project="efhc-import-${scratch##*.}"
  stage_project="${stage_project,,}"
  [[ "$stage_project" != "$source_project" ]] || fail 'Invalid isolation project.'
  local cleanup_stack=false
  local -a isolated
  cleanup_import_stage() {
    local status=$?
    trap - EXIT
    if "$cleanup_stack" && ! "${isolated[@]}" down --volumes --remove-orphans; then
      printf '[EFHC] Isolated import cleanup failed.\n' >&2
      status=1
    fi
    exit "$status"
  }
  trap cleanup_import_stage EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  export EFHC_DRILL_DB_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  export EFHC_DRILL_SOURCE_COMMIT="$identity" EFHC_DRILL_SOURCE_DIR="$root"
  isolated=(docker compose --env-file /dev/null --file "$root/scripts/release/compose.restore-drill.yml" --project-name "$stage_project")
  local resource existing
  for resource in ps network volume; do
    case "$resource" in
      ps) existing="$(docker ps -aq --filter "label=com.docker.compose.project=$stage_project")" ;;
      *) existing="$(docker "$resource" ls --quiet --filter "label=com.docker.compose.project=$stage_project")" ;;
    esac
    [[ -z "$existing" ]] || fail 'Import project already has resources.'
  done
  cleanup_stack=true
  # Build from the verified signed context; a local tag is not proof.
  "${isolated[@]}" build validator
  "${isolated[@]}" up --detach --wait --wait-timeout 120 db
  # Independently generate the signed migration's canonical schema in the
  # isolated cluster before any untrusted archive is passed to pg_restore.
  "${isolated[@]}" exec -T db createdb -U efhc_restore_drill efhc_import_reference
  local reference_url="postgresql+psycopg2://efhc_restore_drill:$EFHC_DRILL_DB_PASSWORD@db:5432/efhc_import_reference"
  "${isolated[@]}" run --rm --no-deps -T \
    -e POSTGRES_DB=efhc_import_reference \
    -e "SYNC_DATABASE_URL=$reference_url" \
    --entrypoint python validator -c \
    'from app.release.database_bootstrap import _upgrade_head; _upgrade_head()'
  schema() {
    "${isolated[@]}" exec -T db pg_dump --schema-only --no-owner --no-acl \
      --username=efhc_restore_drill --dbname="$1" |
      sed -E '/^\\(un)?restrict [A-Za-z0-9]+$/d'
  }
  # A freshly migrated catalog and a restored catalog may be semantically
  # identical but deparse CHECK expressions differently (PG19 flattens AND
  # trees and moves varchar-array casts to individual elements on restore).
  # Compare after applying the *same* native dump/restore lifecycle to the
  # signed reference, before any untrusted input touches this cluster.
  # No SQL normalization, constraint dropping, or comparison exception.
  restore_isolated_dump() {
    local database="$1" dump="$2" error_log="$3"
    "${isolated[@]}" exec -T db pg_restore --exit-on-error --single-transaction \
      --no-owner --no-acl --username=efhc_restore_drill \
      --dbname="$database" < "$dump" 2> "$error_log"
  }
  "${isolated[@]}" exec -T db pg_dump --format=custom --no-owner --no-acl \
    --username=efhc_restore_drill --dbname=efhc_import_reference \
    > "$scratch/reference.dump"
  "${isolated[@]}" exec -T db createdb -U efhc_restore_drill \
    efhc_import_reference_roundtrip
  restore_isolated_dump efhc_import_reference_roundtrip \
    "$scratch/reference.dump" "$scratch/reference.error" ||
    fail 'Signed reference roundtrip failed.'
  schema efhc_import_reference_roundtrip > "$scratch/reference.schema"
  "${isolated[@]}" exec -T db pg_restore --list < "$input" > "$scratch/import.toc"
  grep -Eq '^;[[:space:]]+Dumped from database version: 19([.[:space:]]|$)' \
    "$scratch/import.toc" || fail 'Import dump PostgreSQL major mismatch.'
  restore_isolated_dump efhc_restore_drill "$input" "$scratch/import.error" ||
    fail 'Isolated database import failed.'
  schema efhc_restore_drill > "$scratch/import.schema"
  if ! cmp -s "$scratch/reference.schema" "$scratch/import.schema"; then
    show_database_import_fixture_difference "${4:-}" "$source_project" \
      "$scratch/reference.schema" "$scratch/import.schema"
    fail 'Imported schema differs from signed migration contract.'
  fi
  # Verify encrypted overrides with the source master from the protected
  # configuration. Only that one service key is inherited by the validator.
  python3 "$root/scripts/release/credential_env.py" --exec-with-master "$EFHC_ENV_FILE" -- \
    "${isolated[@]}" run --rm --no-deps -T \
    -e TON_PROVIDER_SECRETS_ENCRYPTION_KEY --entrypoint python validator \
    -m app.release.database_additive_upgrade --verify-credentials
  # Repair only missing required HUB identities in the isolated signed
  # staging database. Existing rows, ordinary deletion and all other
  # data remain unchanged; fingerprint the exact exported result.
  "${isolated[@]}" run --rm --no-deps -T --entrypoint python validator \
    -m app.release.hub_links_reconcile --apply
  capture_database_import_fingerprint "$fingerprint" \
    "${isolated[@]}" run --rm --no-deps -T --entrypoint python validator \
    -m app.release.initial_import_validation
  # Re-export instead of replaying attacker-supplied executable archive
  # on the destination cluster. It contains only inspected schema/data.
  "${isolated[@]}" exec -T db pg_dump --format=custom --no-owner --no-acl \
    --username=efhc_restore_drill --dbname=efhc_restore_drill > "$output"
  "${isolated[@]}" exec -T db pg_restore --list < "$output" >/dev/null
)
# The target must be a fresh project; no bootstrap or application service.
restore_database_import_target() {
  local verified_dump="$1" expected_digest="$2" destination_digest="$3"
  local destination existing
  existing="$(database_volumes)"
  [[ -z "$existing" ]] || fail 'Import destination already has a database volume.'
  "${compose[@]}" up --detach --wait --wait-timeout 240 db
  destination="$(postgres psql --no-psqlrc -v ON_ERROR_STOP=1 -Atc 'SELECT current_database()')"
  [[ "$destination" =~ ^[a-zA-Z0-9_]+$ ]] || fail 'Invalid PostgreSQL database name.'
  [[ "$(postgres psql --no-psqlrc -v ON_ERROR_STOP=1 -Atc \
    "SELECT count(*) FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' AND nspname NOT IN ('information_schema', 'public')")" == 0 ]] ||
    fail 'Initial import database is not empty.'
  postgres pg_restore --exit-on-error --single-transaction --no-owner --no-acl \
    --dbname="$destination" < "$verified_dump"
  "${compose[@]}" run --rm --no-deps -T --entrypoint python migrate \
    -m app.release.database_additive_upgrade --verify-credentials
  capture_database_import_fingerprint "$destination_digest" \
    "${compose[@]}" run --rm --no-deps -T --entrypoint python migrate \
    -m app.release.initial_import_validation
  cmp -s "$expected_digest" "$destination_digest" ||
    fail 'Destination data differs from validated staging data.'

}
