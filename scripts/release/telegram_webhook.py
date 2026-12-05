"""Validate and register the canonical webhook with the Telegram Bot API."""

import json
import re
import sys
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from domain_config import WEBHOOK_PATH, environment, hostname


class WebhookRegistrationError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(opener, url, body=None, headers=None):
    request = Request(url, data=body, headers=headers or {})
    try:
        response = opener.open(request, timeout=20)
    except HTTPError as error:
        response = error
    with response:
        status = response.code
        try:
            data = json.loads(response.read(65536))
        except (ValueError, UnicodeError):
            data = None
    return status, data


def register(document, opener):
    api = hostname(environment(document, "proxy")["API_DOMAIN"])
    backend = environment(document, "backend")
    path = backend.get("TELEGRAM_WEBHOOK_PATH") or WEBHOOK_PATH
    webhook = f"https://{api}{WEBHOOK_PATH}"
    if path != WEBHOOK_PATH or backend.get("TELEGRAM_WEBHOOK_URL") not in (None, "", webhook):
        raise WebhookRegistrationError("The configured webhook differs from the canonical API route")
    token = (backend.get("TELEGRAM_BOT_TOKEN", backend.get("BOT_TOKEN")) or "").strip()
    secret = (backend.get("TELEGRAM_WEBHOOK_SECRET", backend.get("WEBHOOK_SECRET")) or "").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", secret):
        raise WebhookRegistrationError("Invalid Telegram bot credentials")

    status, data = request_json(opener, webhook, b"[]", {
        "Content-Type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": secret,
    })
    if status != 400 or data != {"detail": "INVALID_TELEGRAM_UPDATE"}:
        raise WebhookRegistrationError("HTTPS webhook or its secret failed the no-write probe")

    base = f"https://api.telegram.org/bot{token}"
    status, current = request_json(opener, f"{base}/getWebhookInfo")
    if status != 200 or not isinstance(current, dict) or current.get("ok") is not True:
        raise WebhookRegistrationError("Telegram could not read the current webhook")
    result = current.get("result")
    if not isinstance(result, dict):
        raise WebhookRegistrationError("Invalid Telegram webhook information")
    settings = {"url": webhook, "secret_token": secret, "drop_pending_updates": False}
    max_connections = result.get("max_connections")
    if isinstance(max_connections, int) and 1 <= max_connections <= 100:
        settings["max_connections"] = max_connections
    status, data = request_json(
        opener, f"{base}/setWebhook", json.dumps(settings).encode(), {"Content-Type": "application/json"}
    )
    if status != 200 or not isinstance(data, dict) or data.get("ok") is not True or data.get("result") is not True:
        raise WebhookRegistrationError("Telegram did not confirm the webhook update")
    status, data = request_json(opener, f"{base}/getWebhookInfo")
    if status != 200 or not isinstance(data, dict) or data.get("ok") is not True:
        raise WebhookRegistrationError("Telegram accepted the update, but webhook readback failed")
    if not isinstance(data.get("result"), dict) or data["result"].get("url") != webhook:
        raise WebhookRegistrationError("Telegram webhook readback differs from the canonical URL")
    return webhook


def main():
    try:
        document = json.load(sys.stdin)
        url = register(document, build_opener(ProxyHandler({}), NoRedirect()))
    except WebhookRegistrationError as error:
        raise SystemExit(f"[EFHC] {error}.") from None
    except (KeyError, TypeError, ValueError, OSError):
        raise SystemExit("[EFHC] Webhook configuration or HTTPS request failed.") from None
    print(f"[EFHC] Telegram confirmed {url}.")


if __name__ == "__main__":
    main()
