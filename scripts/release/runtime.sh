#!/usr/bin/env bash

fail() {
  printf '[EFHC] %s\n' "$*" >&2
  exit 1
}

check_private_file() {
  local mode
  [[ -f "$1" && -r "$1" && -O "$1" && ! -L "$1" ]] || fail 'Expected an owner-controlled regular file.'
  mode="$(stat -Lc '%a' -- "$1")"
  (( (8#$mode & 8#077) == 0 )) || fail 'File must have owner-only permissions.'
}

release_config() {
  local checkout
  for command in docker python3 realpath stat; do
    command -v "$command" >/dev/null || fail "Required command missing: $command"
  done
  env_file="$(realpath -e -- "${EFHC_ENV_FILE:-.env}")" || fail 'Release environment file is missing.'
  check_private_file "$env_file"
  if [[ "$env_file" == "$root/"* && "$env_file" != "$root/.env" ]]; then
    fail 'Keep release environment outside the build context or in the excluded root .env.'
  fi
  export EFHC_ENV_FILE="$env_file"

  source_commit="${1:-${EFHC_SOURCE_COMMIT:-}}"
  if [[ -e .git ]]; then
    checkout="$(git rev-parse --verify HEAD)"
    [[ -z "$source_commit" || "$source_commit" == "$checkout" ]] || fail 'Source commit differs from the checkout.'
    [[ -z "$(git status --porcelain --untracked-files=all -- . ':(exclude).env')" ]] || fail 'Release checkout must be clean.'
    source_commit="$checkout"
  fi
  [[ "$source_commit" =~ ^[0-9a-f]{40}$ ]] || fail 'A full release source commit is required.'
  version="$(tr -d '\r\n' < VERSION)"
  [[ "$version" =~ ^(v?[0-9]+\.[0-9]+|(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5}))$ ]] || fail 'Invalid release VERSION.'
  export EFHC_SOURCE_COMMIT="$source_commit" APP_VERSION="$version"
  export EFHC_BACKEND_IMAGE="efhc-backend:$source_commit" EFHC_FRONTEND_IMAGE="efhc-frontend:$source_commit"
  project="${COMPOSE_PROJECT_NAME:-efhc}"
  [[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || fail 'Invalid Compose project name.'
  compose=(env -u POSTGRES_DB -u POSTGRES_USER -u POSTGRES_PASSWORD
    -u DATABASE_URL -u SYNC_DATABASE_URL -u ENV -u BANK_EFHC
    -u APP_DOMAIN -u API_DOMAIN -u ACME_EMAIL -u NEXT_PUBLIC_TWA_RETURN_URL
    -u NEXT_PUBLIC_TON_RPC_ENDPOINT
    docker compose --project-name "$project" --project-directory "$root"
    --file "$root/docker-compose.yml" --env-file "$env_file")

  docker info >/dev/null 2>&1 || fail 'Docker is unavailable.'
  "${compose[@]}" config --format json | python3 -c '
import json
import sys
from urllib.parse import unquote, urlsplit

data = json.load(sys.stdin)["services"]
database = data["db"]["environment"]
for service in ("migrate", "backend", "scheduler"):
    env = data[service]["environment"]
    for name in ("DATABASE_URL", "SYNC_DATABASE_URL"):
        try:
            uri = urlsplit(env[name])
            valid = (
                uri.scheme in {"postgresql", "postgresql+asyncpg", "postgresql+psycopg", "postgresql+psycopg2"}
                and uri.hostname == "db"
                and (uri.port or 5432) == 5432
                and not uri.query and not uri.fragment
                and unquote(uri.path) == "/" + database["POSTGRES_DB"]
                and unquote(uri.username or "") == database["POSTGRES_USER"]
                and unquote(uri.password or "") == database["POSTGRES_PASSWORD"]
            )
        except (KeyError, TypeError, ValueError):
            valid = False
        if not valid:
            sys.exit(f"[EFHC] {service} must use the private Compose PostgreSQL database.")
'
}

database_volumes() {
  docker volume ls --quiet \
    --filter "label=com.docker.compose.project=$project" \
    --filter 'label=com.docker.compose.volume=efhc_postgres_data'
}

verify_runtime() {
  "${compose[@]}" exec -T backend python -m app.release.database_validation || return
  "${compose[@]}" exec -T scheduler python -m app.release.scheduler_healthcheck || return
  [[ "$("${compose[@]}" exec -T frontend cat .efhc-build-id)" == "$source_commit" ]] || fail 'Frontend image source differs.'
}

start_existing_database_runtime() {
  # The restore/update paths already validated the database. Do not run the
  # clean-install bootstrap, whose seeding is owned by the first-start path.
  "${compose[@]}" up --detach --no-deps --wait --wait-timeout 240 backend scheduler frontend proxy || return
  verify_runtime
}

postgres() {
  "${compose[@]}" exec -T db sh -ceu '
    export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB"
    exec "$@"
  ' efhc "$@"
}
