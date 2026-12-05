#!/usr/bin/env bash
set -euo pipefail
umask 077

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$root"

fail() {
  printf '[EFHC] %s\n' "$*" >&2
  exit 1
}

[[ $# -eq 0 ]] || fail 'Configure the first start through the release environment.'
for command in docker python3 realpath stat; do
  command -v "$command" >/dev/null || fail "Required command missing: $command"
done

env_file="$(realpath -e -- "${EFHC_ENV_FILE:-.env}")" || fail 'Release environment file is missing.'
[[ -f "$env_file" && -r "$env_file" ]] || fail 'Release environment file is unreadable.'
if [[ "$env_file" == "$root/"* && "$env_file" != "$root/.env" ]]; then
  fail 'Keep release environment outside the build context or in the excluded root .env.'
fi
mode="$(stat -Lc '%a' -- "$env_file")"
(( (8#$mode & 8#077) == 0 )) || fail 'Release environment must have owner-only permissions.'
export EFHC_ENV_FILE="$env_file"

source_commit="${EFHC_SOURCE_COMMIT:-}"
if [[ -e .git ]]; then
  checkout="$(git rev-parse --verify HEAD)"
  [[ -z "$source_commit" || "$source_commit" == "$checkout" ]] || fail 'Source commit differs from the checkout.'
  [[ -z "$(git status --porcelain --untracked-files=all -- . ':(exclude).env')" ]] || fail 'Release checkout must be clean.'
  source_commit="$checkout"
fi
[[ "$source_commit" =~ ^[0-9a-f]{40}$ ]] || fail 'A full release source commit is required.'
version="$(tr -d '\r\n' < VERSION)"
[[ "$version" =~ ^v?[0-9]+\.[0-9]+$ ]] || fail 'Invalid release VERSION.'
export EFHC_SOURCE_COMMIT="$source_commit" APP_VERSION="$version"
export EFHC_BACKEND_IMAGE="efhc-backend:$source_commit" EFHC_FRONTEND_IMAGE="efhc-frontend:$source_commit"
project="${COMPOSE_PROJECT_NAME:-efhc}"
[[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || fail 'Invalid Compose project name.'
compose=(docker compose --project-name "$project" --env-file "$env_file")

docker info >/dev/null || fail 'Docker is unavailable.'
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

existing="$(docker volume ls --quiet \
  --filter "label=com.docker.compose.project=$project" \
  --filter 'label=com.docker.compose.volume=efhc_postgres_data')"
[[ -z "$existing" ]] || fail 'An existing database requires the verified update or recovery procedure.'

"${compose[@]}" up --build --detach --wait --wait-timeout 240
"${compose[@]}" exec -T backend python -m app.release.database_validation
"${compose[@]}" exec -T scheduler python -m app.release.scheduler_healthcheck
[[ "$("${compose[@]}" exec -T frontend cat .efhc-build-id)" == "$source_commit" ]] || fail 'Frontend image source differs.'
printf '[EFHC] First start healthy for %s (%s)\n' "$version" "$source_commit"
