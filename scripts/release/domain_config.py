"""Stage and validate the domain values for an existing Compose release."""

import argparse
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


WEBHOOK_PATH = "/api/tg/webhook"
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def hostname(value):
    value = value.lower()
    labels = value.split(".")
    if (len(value) > 253 or len(labels) < 2 or all(label.isdigit() for label in labels)
            or not all(HOST_LABEL.fullmatch(label) for label in labels)):
        raise ValueError("Expected an ASCII DNS hostname")
    return value


def environment(document, service):
    return document["services"][service].get("environment", {})


def changes(document, app, api):
    proxy = environment(document, "proxy")
    backend = environment(document, "backend")
    frontend = environment(document, "frontend")
    old = {proxy["APP_DOMAIN"].lower(), proxy["API_DOMAIN"].lower()}
    options = {
        "APP_DOMAIN": app,
        "API_DOMAIN": api,
        "APP_URL": f"https://{app}",
        "FRONTEND_URL": f"https://{app}",
        "BACKEND_URL": f"https://{api}",
        "WEBAPP_URL": f"https://{app}/app",
        "WEB_PROFILE_PUBLIC_URL": f"https://{app}/web-profile",
        "WEBHOOK_URL": f"https://{api}{WEBHOOK_PATH}",
        "TELEGRAM_WEBHOOK_URL": f"https://{api}{WEBHOOK_PATH}",
        "TELEGRAM_WEBHOOK_PATH": WEBHOOK_PATH,
    }
    origins = backend.get("CORS_ALLOW_ORIGINS")
    if origins:
        values = [origin.strip() for origin in origins.split(",") if origin.strip()]
        options["CORS_ALLOW_ORIGINS"] = ",".join(
            dict.fromkeys([*(origin for origin in values if urlsplit(origin).hostname not in old), f"https://{app}"])
        )
    trusted = backend.get("TRUSTED_HOSTS")
    if trusted:
        hosts = json.loads(trusted)
        if not isinstance(hosts, list) or not all(isinstance(host, str) for host in hosts):
            raise ValueError("Invalid trusted hosts")
        if hosts:
            options["TRUSTED_HOSTS"] = json.dumps(
                list(dict.fromkeys([*(host for host in hosts if host.lower() not in old), app, api])),
                separators=(",", ":"),
            )
    return_url = frontend.get("NEXT_PUBLIC_TWA_RETURN_URL")
    if return_url and urlsplit(return_url).hostname in old:
        path = urlsplit(return_url)
        options["NEXT_PUBLIC_TWA_RETURN_URL"] = path._replace(scheme="https", netloc=app).geturl()
    return options


def update_lines(source, values):
    entry = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z_0-9]*)\s*=")
    retained = [
        line for line in source.splitlines(keepends=True)
        if not ((match := entry.match(line)) and match[1] in values)
    ]
    contents = "".join(retained)
    if contents and not contents.endswith("\n"):
        contents += "\n"
    return contents + "".join(f"{name}={json.dumps(value, ensure_ascii=False)}\n" for name, value in values.items())


def validate(before, after, changeset, app):
    if before["services"].keys() != after["services"].keys():
        raise ValueError("Compose services differ")
    managed = set(changeset)
    for service in before["services"]:
        old, new = environment(before, service), environment(after, service)
        stable = (old.keys() | new.keys()) - managed - {"EFHC_PUBLIC_ORIGIN"}
        if any(old.get(key) != new.get(key) for key in stable):
            raise ValueError("Unrelated Compose configuration changed")
        if before["services"][service].get("image") != after["services"][service].get("image"):
            raise ValueError("Compose image changed")
    if environment(before, "db") != environment(after, "db") or before["volumes"] != after["volumes"]:
        raise ValueError("Database configuration changed")
    for service in ("backend", "scheduler", "migrate"):
        if any(environment(after, service).get(key) != value for key, value in changeset.items()):
            raise ValueError("A runtime service has inconsistent domain values")
    if any(environment(after, "proxy").get(key) != changeset[key] for key in ("APP_DOMAIN", "API_DOMAIN")):
        raise ValueError("Proxy domain configuration differs")
    frontend = environment(after, "frontend")
    if frontend.get("EFHC_PUBLIC_ORIGIN") != f"https://{app}":
        raise ValueError("Frontend public origin differs")
    if "NEXT_PUBLIC_TWA_RETURN_URL" in changeset and frontend.get("NEXT_PUBLIC_TWA_RETURN_URL") != changeset["NEXT_PUBLIC_TWA_RETURN_URL"]:
        raise ValueError("Frontend return URL differs")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("current", type=Path)
    parser.add_argument("app")
    parser.add_argument("api")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--stage", nargs=2, type=Path, metavar=("ENV", "OUTPUT"))
    actions.add_argument("--validate", type=Path, metavar="COMPOSE")
    args = parser.parse_args()
    try:
        app, api = hostname(args.app), hostname(args.api)
        if app == api:
            raise ValueError("App and API require distinct hostnames")
        before = json.loads(args.current.read_bytes())
        managed = changes(before, app, api)
        if args.stage:
            original, candidate = args.stage
            candidate.write_text(update_lines(original.read_text(), managed))
        else:
            validate(before, json.loads(args.validate.read_bytes()), managed, app)
    except (OSError, ValueError, KeyError, TypeError):
        raise SystemExit("[EFHC] Domain preflight rejected the prospective configuration.") from None


if __name__ == "__main__":
    main()
