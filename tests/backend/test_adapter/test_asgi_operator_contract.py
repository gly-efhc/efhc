"""Runtime smoke without a database connection: route/auth guards only.

The Neon DB is intentionally never contacted here. True Neon integration tests
require a private TEST DSN, which must not be embedded in these artifacts.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def test_asgi_route_registration_and_tonconnect_proof_payload_offline():
    root = Path(__file__).resolve().parents[3]
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHON_DOTENV_DISABLED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "DEMO_DATASET": "legacy",
        "PYTHONPATH": f"{root}:{root / 'backend'}:{root / 'environments/test'}",
        "EFHC_DEMO_ENABLED": "1",
        "DEMO_DATABASE_URL": "postgresql+asyncpg://efhc_test:fake@ep-fragrant-feather-zaribpm5.c-2.eu-west-2.aws.neon.tech/neondb?sslmode=require",
        "DEMO_NEON_HOST": "ep-fragrant-feather-zaribpm5.c-2.eu-west-2.aws.neon.tech",
        "DEMO_OPERATOR_PASSWORD": "smoke-test-operator-password-12345",
        "DEMO_INITIAL_GLOBAL_ID": "0000000002",
        "SECRET_KEY": "EFHC-smoke-only-secret-0123456789-not-for-prod",
        "ENV": "local",
        "FRONTEND_URL": "https://gly-efhc.github.io",
        "HUB_EFHC_BUY_URL": "",
        "ALLOW_REAL_FUNDS": "false",
        "RUN_EMBEDDED_TON_AGENT": "false",
    }
    script = r'''
import asyncio
import uuid
from datetime import timedelta
import httpx
from app.core.security_core import create_jwt_token
from demo_backend.asgi import app, SESSIONS
import demo_backend.asgi as demo_asgi
from contextlib import asynccontextmanager
from unittest.mock import patch
from app.core.database_core import fastapi_db_dependency
from app.routes import admin_logs_routes
import tempfile
from pathlib import Path

class GuardResult:
    def __init__(self, allowed): self.allowed = allowed
    def scalar_one(self): return self.allowed

class OwnerResult:
    def __init__(self, owner): self.owner = owner
    def scalar_one_or_none(self): return self.owner

class TelegramIdentityRows:
    def all(self): return []

class GuardDb:
    active_owner = True

    async def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        if sql == ("SELECT global_id FROM efhc_core.users "
                   "WHERE global_id = :global_id AND is_active IS TRUE LIMIT 1"):
            assert params == {"global_id": 2}, params
            return OwnerResult(2 if self.active_owner else None)
        if sql == ("SELECT provider_subject FROM efhc_core.user_identities "
                   "WHERE global_id = :global_id AND provider = :provider "
                   "AND provider_tenant = 'default' AND status = 'active' "
                   "AND is_verified = TRUE ORDER BY is_primary DESC, id ASC"):
            assert params == {"global_id": 2, "provider": "telegram"}, params
            # TEST operator has an active canonical owner but no verified
            # Telegram identity; the existing TEST subject adapter is separate.
            return TelegramIdentityRows()
        assert 'efhc_core.users' in sql and 'NOT EXISTS' in sql, statement
        return GuardResult(params == {"gid": 2})

@asynccontextmanager
async def isolated_db():
    yield GuardDb()

async def isolated_dependency():
    yield GuardDb()

demo_asgi.db_session = isolated_db
app.dependency_overrides[fastapi_db_dependency] = isolated_dependency
from app.identity.auth_dependencies import get_auth_session_service
from app.identity.auth_runtime_services import AuthSessionService
# The fake DSN is never used: stub out only the DB-backed factory. The real
# authenticate implementation + DEMO operator-session bridge still runs.
app.dependency_overrides[get_auth_session_service] = lambda: AuthSessionService.__new__(AuthSessionService)
async def main():
    session = SESSIONS.issue("0000000002")
    headers = {"Authorization": "Bearer " + session.token, "Origin": "https://gly-efhc.github.io"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        docs = await client.get("/openapi.json")
        assert docs.status_code == 200
        paths = docs.json()["paths"]
        for p in ("/api/sync/me", "/api/panels/activate", "/api/exchange/convert",
                  "/api/admin/reports/overview", "/api/wallets/tonconnect/proof-payload",
                  "/api/wallets/tonconnect/check-proof", "/api/wallets/connect",
                  "/api/staging/login", "/api/staging/select-global-id"):
            assert p in paths, p
        auth = await client.get("/api/auth/session", headers=headers)
        assert auth.status_code == 200, auth.text
        assert auth.json()["global_id"] == "0000000002"
        proof = await client.get("/api/wallets/tonconnect/proof-payload", headers=headers)
        assert proof.status_code == 200, proof.text
        proof_data = proof.json()
        assert proof_data["ton_proof_payload"].startswith("efhc_bind_compact.")
        assert len(proof_data["ton_proof_payload"].encode("utf-8")) <= 128
        assert proof_data["ton_proof_payload"] == proof_data["payload_token"]
        assert proof_data["domain"] == "gly-efhc.github.io"
        # The real owner dependency must still refuse proof issuance if the
        # canonical user is inactive, even for an operator with a valid session.
        GuardDb.active_owner = False
        try:
            inactive = await client.get("/api/wallets/tonconnect/proof-payload", headers=headers)
            assert inactive.status_code == 409, inactive.text
        finally:
            GuardDb.active_owner = True
        forbidden = await client.post("/api/staging/topup", headers=headers, json={"amount_efhc":"1.00000000"})
        assert forbidden.status_code == 403, forbidden.text
        unauth = await client.get("/api/staging/routes")
        assert unauth.status_code == 401, unauth.text
        # The real TEST gateway must forward only the two exact download
        # paths, not Admin ticket creation or any other Admin read.
        denied_ticket = await client.post("/api/admin/logs/export-ticket", json={})
        assert denied_ticket.status_code == 401, denied_ticket.text
        denied_admin = await client.get("/api/admin/reports/overview")
        assert denied_admin.status_code == 401, denied_admin.text
        # Website GET is only the no-write landing. Only the exact POST redirect
        # path accepts a scoped ticket; an invalid ticket is rejected before DB.
        landing = await client.get("/api/tasks/visit/open")
        assert landing.status_code == 200, landing.text
        assert landing.headers["cache-control"] == "no-store"
        assert "location.hash" in landing.text
        rejected = await client.post("/api/tasks/visit/redirect", data={"ticket":"forged"})
        assert rejected.status_code == 400, rejected.text
        assert (await client.get("/api/tasks/visit/redirect")).status_code == 401
        assert (await client.post("/api/tasks/visit/open", data={"ticket":"forged"})).status_code == 401
        assert (await client.post("/api/tasks/claim", json={"task_id":"6","website_ticket":"forged"})).status_code == 401
        # Partner callback is the only public partner route; malformed proof never touches DB or echoes input.
        callback = "/api/tasks/partner/callback"
        bad = await client.post(callback, json={"attempt":"sensitive-invalid-attempt", "signature":"sensitive-invalid-signature"})
        assert bad.status_code == 400 and "sensitive-invalid" not in bad.text, bad.text
        oversized = await client.post(callback, content=b"x"*4097, headers={"content-type":"application/json"})
        assert oversized.status_code == 400, oversized.text
        assert (await client.get(callback)).status_code == 401
        assert (await client.post("/api/tasks/partner/start", json={"task_id":"6"})).status_code == 401
        assert callback in paths and "/api/tasks/partner/start" in paths
        schema = paths[callback]["post"]["requestBody"]["content"]["application/json"]["schema"]
        assert set(schema["required"]) == {"attempt","partner_id","event","timestamp","telegram_subject","signature"}
        assert schema["additionalProperties"] is False
        endpoint = "/api/admin/logs/export-download"
        wrong = await client.get(endpoint, params={"download_token": "Z" * 43})
        assert wrong.status_code == 404, wrong.text
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "scoped.csv"
            file.write_bytes(b"isolated-fixture\n")
            token = admin_logs_routes.DOWNLOADS.issue(file, "scoped.csv", "text/csv")
            try:
                origin_headers = {"Origin": "https://web.telegram.org"}
                forbidden_origin = await client.get(endpoint, params={"download_token": token},
                    headers={"Origin": "https://untrusted.example"})
                assert forbidden_origin.status_code == 403, forbidden_origin.text
                head = await client.head(endpoint, params={"download_token": token}, headers=origin_headers)
                assert head.status_code == 200, head.text
                assert head.headers["content-disposition"] == 'attachment; filename="scoped.csv"'
                downloaded = await client.get(endpoint, params={"download_token": token}, headers=origin_headers)
                assert downloaded.status_code == 200, downloaded.text
                assert downloaded.content == b"isolated-fixture\n"
                assert downloaded.headers["cache-control"] == "no-store" or downloaded.headers["cache-control"] == "private, no-store"
            finally:
                admin_logs_routes.DOWNLOADS.release(token)
        # Exact signed Shop cancellation must reach the actual handler.
        # Invalid JSON deliberately prevents database access in this smoke.
        grant = create_jwt_token(
            "shop_session",
            expires_delta=timedelta(minutes=10),
            extra={
                "kind": "shop_session", "aud": "efhc_shopfront",
                "global_id": "0000000002",
                "source_session_id": str(uuid.uuid4()),
                "source_provider": "telegram",
                "shop_origin": "https://gly-efhc.github.io",
            },
        )
        shop_headers = {
            "X-EFHC-Handoff": grant,
            "Origin": "https://gly-efhc.github.io",
            "Idempotency-Key": "isolated-shop-rejection",
        }
        abort_path = "/api/shopfront/intent-abort"
        forwarded = await client.post(abort_path, headers=shop_headers, json={})
        assert forwarded.status_code == 422, forwarded.text
        assert (await client.get(abort_path, headers=shop_headers)).status_code == 401
        assert (await client.post(abort_path, json={})).status_code == 401
        assert (await client.post(abort_path, headers={**shop_headers,
            "X-EFHC-Handoff": "forged"}, json={})).status_code == 401
        assert (await client.post(abort_path, headers={**shop_headers,
            "Origin": "https://untrusted.example"}, json={})).status_code == 403
        assert (await client.get("/api/admin/reports/overview",
            headers=shop_headers)).status_code == 401
        protected = SESSIONS.issue("0000000088")
        denied = await client.get("/api/auth/session", headers={"Authorization": "Bearer " + protected.token})
        assert denied.status_code == 403, denied.text
        assert SESSIONS.get(protected.token) is None
        print("ASGI_ROUTE_AND_TONCONNECT_SMOKE_PASS", len(paths))
with patch("socket.socket.connect", side_effect=AssertionError("Network access forbidden in offline test")):
    asyncio.run(main())
'''
    p = subprocess.run([sys.executable, "-c", script], cwd=root, env=env, text=True,
                       capture_output=True, timeout=35)
    assert p.returncode == 0, (p.stdout[-3000:] + "\n" + p.stderr[-3500:])
    assert "ASGI_ROUTE_AND_TONCONNECT_SMOKE_PASS" in p.stdout
