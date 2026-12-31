"""Native HTTP adapter tests; no socket, SSH, keys or VPS writes."""
import hashlib
import io
import json
import unittest
from email.message import Message
from urllib.parse import urlencode

from bridge import release_setup_bootstrap as boot
from bridge.release_setup.setup import SetupCandidate, FIXTURE
from bridge.release_setup_web import handler


CODE = "EFHC_SYNTHETIC_TEST_ONLY_LOCAL_01234567890"


class NativeSetupTests(unittest.TestCase):
    def setUp(self):
        self.redeemed = 0
        self.owner = SetupCandidate.from_public_tree(
            origin=boot.ORIGIN, access_code_digest=hashlib.sha256(
                CODE.encode()).hexdigest(), redeem=self.redeem)
        self.fixture = SetupCandidate.from_public_tree(
            origin=boot.ORIGIN, access_code=CODE)
        self.handler = handler(self.owner, self.fixture)

    def redeem(self):
        self.redeemed += 1
        return self.redeemed == 1

    def call(self, path, fields=None, cookie="", origin=boot.ORIGIN,
             proto="https", host="efhc-release-bridge.onrender.com"):
        instance = object.__new__(self.handler)
        instance.path = path
        instance.command = "POST" if fields is not None else "GET"
        instance.headers = Message()
        for k, v in {"Host": host, "X-Forwarded-Proto": proto,
                     "Origin": origin, "Cookie": cookie}.items():
            instance.headers[k] = v
        payload = urlencode(fields or {}).encode()
        if fields is not None:
            instance.headers["Content-Length"] = str(len(payload))
            instance.headers["Content-Type"] = "application/x-www-form-urlencoded"
        instance.rfile = io.BytesIO(payload)
        responses = []
        instance.respond = lambda code, data, headers=(): responses.append(
            (code, data, dict(headers)))
        instance.dispatch()
        return responses[0]

    def test_distinct_fixture_does_not_consume_owner(self):
        status, _, headers = self.call("/setup-proof/auth", {"code": CODE})
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/setup-proof")
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.assertTrue(cookie.startswith("__Host-efhc_fixture="))
        status, page, _ = self.call("/setup-proof", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertIn(b"/setup-proof/validate", page)
        import re
        csrf = re.search(rb'name="csrf" value="([^"]+)"', page).group(1).decode()
        status, _, _ = self.call("/setup-proof/validate",
                                 dict(FIXTURE, csrf=csrf), cookie)
        self.assertEqual(status, 200)
        self.assertEqual(self.redeemed, 0)
        self.assertEqual(self.call("/setup/auth", {"code": CODE})[0], 303)
        self.assertEqual(self.redeemed, 1)
        self.assertEqual(self.call("/setup/auth", {"code": CODE})[0], 410)

    def test_native_post_referrer_policy_preserves_strict_origin(self):
        status, page, headers = self.call("/setup")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Referrer-Policy"], "strict-origin")
        self.assertIn(b'<meta name="referrer" content="strict-origin">', page)
        self.assertNotIn(b'content="no-referrer"', page)
        # Null remains rejected; real browser same-origin form sends Origin.
        self.assertEqual(self.call("/setup/auth", {"code": CODE},
                                   origin="null")[0], 400)
        self.assertEqual(self.redeemed, 0)
        self.assertEqual(self.call("/setup/auth", {"code": CODE})[0], 303)

    def test_http_host_origin_and_credentials(self):
        self.assertEqual(self.call("/setup", proto="http")[0], 400)
        self.assertEqual(self.call("/setup", host="attacker.invalid")[0], 400)
        self.assertEqual(self.call("/setup?secret=fixture")[0], 400)
        self.assertEqual(self.call("/setup/auth", {"code": CODE},
                                   origin="https://attacker.invalid")[0], 400)
        self.assertEqual(self.redeemed, 0)

    def test_fixed_gateway_code_compiles_and_pinned_archive(self):
        compile(boot.INIT, "<fixed-init>", "exec")
        compile(boot.GATEWAY, "<fixed-gateway>", "exec")
        compile(boot.RENEW, "<fixed-renewal>", "exec")
        compile(boot.RENEW_STATUS, "<fixed-renewal-status>", "exec")
        compile(boot.CLAIM_STATUS, "<fixed-claim-status>", "exec")
        self.assertIn('state.json', boot.CLAIM_STATUS)
        self.assertIn('env_present', boot.CLAIM_STATUS)
        self.assertNotIn('staged_env.open', boot.CLAIM_STATUS)
        self.assertNotIn('staged_env.read', boot.CLAIM_STATUS)
        self.assertNotIn('signed.ready', boot.CLAIM_STATUS)
        self.assertIn('owner-session.redeemed', boot.RENEW)
        self.assertIn('state/claim', boot.RENEW)
        self.assertIn('work/input/release.env', boot.RENEW)
        self.assertIn('EXPIRED_UNUSED_READY', boot.RENEW_STATUS)
        self.assertNotIn('tarfile', boot.RENEW)
        self.assertNotIn('--apply', boot.RENEW)
        self.assertNotIn('signed.ready', boot.RENEW_STATUS)
        self.assertIn(boot.SFX_SHA, boot.init_command())
        self.assertRegex(boot.AUTH, r"^[a-f0-9]{32}$")
        self.assertEqual(boot.OLD_META['authorization_id'], boot.AUTH + 'b')
        self.assertTrue(boot.gateway_command().endswith("/gateway.py"))
        self.assertNotIn("--apply", boot.gateway_command())
        self.assertNotIn(CODE, boot.init_command())
        self.assertNotEqual(hashlib.sha256(boot.GATEWAY.encode()).hexdigest(),
                            boot.PRIOR_GATEWAY_SHA)
        self.assertIn('old_hash != PRIOR_GATEWAY_SHA', boot.INIT)
        self.assertIn('access_digest', boot.GATEWAY)


if __name__ == "__main__":
    unittest.main()
