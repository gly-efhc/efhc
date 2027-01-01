#!/usr/bin/env python3
"""Check literal, deployment-time bindings before the managed release engine mutates state.

This is not a dotenv loader. Compose remains the authority for interpolation,
DSNs, and runtime configuration. Required operator bindings must be literal
single-line values; all other ENV assignments are untouched.
"""
from pathlib import Path
import json
import re
import sys
from urllib.parse import urlsplit

from domain_config import hostname

COMMON = {
    "ENV", "EFHC_DEPLOYMENT_MODE", "APP_DOMAIN", "API_DOMAIN", "ACME_EMAIL",
    "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "SECRET_KEY",
    "CRON_SECRET", "TELEGRAM_WEBHOOK_SECRET", "BANK_EFHC", "BANK_INITIAL_BALANCE_EFHC",
}
PRODUCTION = {
    "BOT_USERNAME", "NEXT_PUBLIC_TWA_RETURN_URL", "TELEGRAM_BOT_TOKEN",
    "AUTH_PROVIDER_FLAGS", "TON_NETWORK", "TON_MAIN_WALLET", "TON_NFT_COLLECTION",
}
OPTIONAL_PROVIDER_KEYS = {"TON_API_KEY", "TONCENTER_API_KEY"}
OBSERVED = (
    COMMON | PRODUCTION | OPTIONAL_PROVIDER_KEYS
    | {"ALLOW_REAL_FUNDS", "ADS_TEST_MODE"}
)
PLACEHOLDERS = {"", "changeme", "change_me", "placeholder", "fill", "fill_me"}


def literal(raw):
    raw = raw.strip()
    if raw.startswith("'"):
        m = re.fullmatch(r"'([^']*)'(?:[ \t]+#.*)?", raw)
        if m:
            return m[1]
    elif raw.startswith('"'):
        m = re.fullmatch(r'"([^"\\$]*)"(?:[ \t]+#.*)?', raw)
        if m:
            return m[1]
    else:
        value = re.split(r"[ \t]+#", raw, maxsplit=1)[0].strip()
        if not re.search(r"[\s'\"\\$]", value):
            return value
    raise ValueError("unsupported literal")


def auth_flags_enabled(value):
    """Require the two approved production login providers, not test/mock ones."""
    try:
        flags = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return False
    return (isinstance(flags, dict) and set(flags) == {"telegram", "ton"}
            and all(flag is True for flag in flags.values()))


def bindings(path):
    values, invalid = {}, set()
    if path.stat().st_size > 1024 * 1024:
        raise ValueError("ENV exceeds size limit")
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^[ \t]*(?:export[ \t]+)?([A-Z][A-Z0-9_]*)[ \t]*=(.*)$", line)
        if not match or match[1] not in OBSERVED:
            continue
        name, raw = match.groups()
        if name in values or name in invalid:
            invalid.add(name)
            continue
        try:
            values[name] = literal(raw)
        except ValueError:
            invalid.add(name)
    return values, invalid


def telegram_mini_app_return_url(value, bot_username):
    """Match the configured bot and a named or Main Mini App link."""
    match = re.fullmatch(
        r"(?i:https://t\.me/)([A-Za-z0-9_]{5,32})"
        r"(/[A-Za-z0-9_]{3,30})?(?:\?([^#\s]*))?", value,
        flags=re.ASCII)
    if (match is None
            or match.group(1).lower() != bot_username.lower()
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        return False
    if match.group(2):
        return True
    # A bare bot username opens a chat; Main Mini App links must
    # explicitly include startapp. mode is the optional official modifier.
    query = match.group(3) or ""
    start = r"startapp(?:=[A-Za-z0-9_-]*)?"
    mode = r"mode=(?:compact|fullscreen)"
    return re.fullmatch(
        rf"(?:{start}(?:&{mode})?|{mode}&{start})", query) is not None


def validate(path):
    env, invalid = bindings(path)
    def value(name):
        return env.get(name, "")
    def require(names):
        invalid.update(name for name in names if value(name).lower() in PLACEHOLDERS
                       or value(name).startswith("<"))
    require(COMMON)
    for name in ("APP_DOMAIN", "API_DOMAIN"):
        try:
            hostname(value(name))
        except ValueError:
            invalid.add(name)
    if value("APP_DOMAIN").lower() == value("API_DOMAIN").lower():
        invalid.update(("APP_DOMAIN", "API_DOMAIN"))
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value("ACME_EMAIL")):
        invalid.add("ACME_EMAIL")
    for name in ("SECRET_KEY", "CRON_SECRET"):
        if len(value(name)) < 32:
            invalid.add(name)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value("TELEGRAM_WEBHOOK_SECRET")):
        invalid.add("TELEGRAM_WEBHOOK_SECRET")

    # Local integration fixtures are not production profiles. Do not allow
    # a stage/local flag to bypass the production contract on public domains.
    fixture = (
        value("EFHC_DEPLOYMENT_MODE") == "local" and value("ENV") == "stage"
        and value("APP_DOMAIN").endswith(".localhost")
        and value("API_DOMAIN").endswith(".localhost")
        and value("ALLOW_REAL_FUNDS").lower() == "false"
    )
    if not fixture:
        if value("EFHC_DEPLOYMENT_MODE") != "production":
            invalid.add("EFHC_DEPLOYMENT_MODE")
        if value("ENV") not in {"prod", "production"}:
            invalid.add("ENV")
        require(PRODUCTION)
        # OWNER may configure either provider after commissioning. Reject
        # an explicitly supplied placeholder, but not an absent key.
        require(name for name in OPTIONAL_PROVIDER_KEYS
                if value(name).strip())
        if not auth_flags_enabled(value("AUTH_PROVIDER_FLAGS")):
            invalid.add("AUTH_PROVIDER_FLAGS")
        for name in ("APP_DOMAIN", "API_DOMAIN"):
            host = value(name).lower()
            if host.endswith((".localhost", ".invalid", ".test", ".example", ".local")) or host in {
                "example.com", "example.org", "example.net"
            }:
                invalid.add(name)
        if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", value("BOT_USERNAME")):
            invalid.add("BOT_USERNAME")
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", value("TELEGRAM_BOT_TOKEN")):
            invalid.add("TELEGRAM_BOT_TOKEN")
        if value("TON_NETWORK") != "mainnet":
            invalid.add("TON_NETWORK")
        if value("ADS_TEST_MODE").lower() not in {"", "false", "0"}:
            invalid.add("ADS_TEST_MODE")
        try:
            url = urlsplit(value("NEXT_PUBLIC_TWA_RETURN_URL"))
            # Legacy releases used the hosted web origin; allow that existing
            # binding during upgrades. It is not a Telegram return link.
            legacy = (url.scheme == "https" and not url.username
                      and not url.password
                      and url.hostname != "t.me"
                      and url.hostname == value("APP_DOMAIN").lower())
            telegram = telegram_mini_app_return_url(
                value("NEXT_PUBLIC_TWA_RETURN_URL"), value("BOT_USERNAME"))
            if not (legacy or telegram):
                raise ValueError("invalid return target")
        except ValueError:
            invalid.add("NEXT_PUBLIC_TWA_RETURN_URL")
    if invalid:
        raise ValueError("Заполните или исправьте параметры: " + ", ".join(sorted(invalid)))
    return "local" if fixture else "production"


def main():
    profile_only = len(sys.argv) == 3 and sys.argv[1] == "--profile"
    if len(sys.argv) != 2 and not profile_only:
        raise SystemExit("[EFHC] Требуется путь к защищённому ENV-файлу.")
    try:
        profile = validate(Path(sys.argv[-1]))
    except ValueError as exc:
        # Only our controlled error strings may be disclosed, never a parser
        # exception containing input values.
        message = str(exc)
        if message.startswith("Заполните или исправьте параметры: "):
            raise SystemExit("[EFHC] " + message) from None
        raise SystemExit("[EFHC] Невозможно проверить формат ENV.") from None
    except (OSError, UnicodeError):
        raise SystemExit("[EFHC] Невозможно прочитать ENV.") from None
    print(profile if profile_only else "[EFHC] Обязательные параметры ENV проверены; значения не выводятся.")


if __name__ == "__main__":
    main()
