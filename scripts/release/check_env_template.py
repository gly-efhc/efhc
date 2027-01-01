#!/usr/bin/env python3
"""Check source-owned ENV names and the distributed release template, without loading secrets."""

import ast
from pathlib import Path
import re

from deployment_preflight import auth_flags_enabled, literal


def validate(root):
    template = (root / ".env.example").read_text()
    pattern = re.compile(r"^[ \t]*(#[ \t]*)?([A-Z][A-Z0-9_]*)[ \t]*=[ \t]*(.*?)[ \t]*$", re.M)
    names, active = set(), {}
    for comment, name, value in pattern.findall(template):
        if name in names:
            raise ValueError(f"Duplicate template name: {name}")
        names.add(name)
        if not comment:
            active[name] = value
    tree = ast.parse((root / "backend/app/core/config_core.py").read_text())
    settings = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Settings")
    fields = {node.target.id for node in settings.body
              if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
              and re.fullmatch(r"[A-Z][A-Z0-9_]*", node.target.id)}
    compose = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", (root / "docker-compose.yml").read_text()))
    missing = (fields | compose) - names
    if missing:
        raise ValueError("Unlisted Settings/Compose names: " + ", ".join(sorted(missing)))
    deferred = {"APP_DOMAIN", "API_DOMAIN", "ACME_EMAIL", "BOT_USERNAME", "NEXT_PUBLIC_TWA_RETURN_URL"}
    secrets = {"POSTGRES_PASSWORD", "SECRET_KEY", "CRON_SECRET", "TELEGRAM_BOT_TOKEN",
               "TELEGRAM_WEBHOOK_SECRET", "TON_API_KEY", "TONCENTER_API_KEY",
               "ADS_SECRETS_ENCRYPTION_KEY", "TON_PROVIDER_SECRETS_ENCRYPTION_KEY", "ADS_BUILTIN_SECRET", "ADSGRAM_BOT_TOKEN",
               "MONETAG_POSTBACK_SECRET", "ADMAVEN_API_KEY", "ADMAVEN_POSTBACK_SECRET"}
    if (deferred | secrets) - names:
        raise ValueError("Missing deployment or secret slots")
    if any(active.get(name, "").strip() for name in deferred | secrets):
        raise ValueError("Distributed ENV contains a filled deployment/secret slot")
    for name in ("GEN_PER_SEC_BASE_KWH", "GEN_PER_SEC_VIP_KWH", "EFHC_DECIMALS",
                 "PANEL_LIFETIME_DAYS", "EFHC_JETTON_MASTER_ADDRESS",
                 "USDT_JETTON_MASTER_ADDRESS", "EFHC_JETTON_DECIMALS"):
        if name in active:
            raise ValueError(f"Retired code-only setting active: {name}")
    if not auth_flags_enabled(literal(active.get("AUTH_PROVIDER_FLAGS", ""))):
        raise ValueError("Portable template must enable Telegram and TON login")
    if active.get("TON_NETWORK") != "mainnet":
        raise ValueError("Portable template must use TON mainnet")
    print(f"Settings: {len(fields)}; Compose: {len(compose)}; template: {len(names)} names")


if __name__ == "__main__":
    try:
        validate(Path(__file__).resolve().parents[2])
    except (OSError, ValueError, StopIteration, SyntaxError) as exc:
        raise SystemExit(f"[EFHC] {exc}") from None
