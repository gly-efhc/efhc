"""Offline WSGI checks; all values are synthetic."""
import io
import re
import unittest
from urllib.parse import urlencode
from bridge.release_setup.setup import (COOKIE, FIXTURE, InstallClaim, InstallRequest,
                   SetupCandidate, input_shape)


def make_app(**options):
    return SetupCandidate.from_public_tree(**options)


class SetupTests(unittest.TestCase):
    origin = "https://setup.example.invalid"
    code = "SYNTHETIC_ONLY_TEST_ACCESS_CODE_123456"
    request = InstallRequest("a" * 64, "synthetic-owner-approval")

    def setUp(self):
        self.time = 100
        self.calls = []
        self.ready = True

    def create(self, real=False, **options):
        params = dict(origin=self.origin,
                      access_code=self.code, now=lambda: self.time)
        if real:
            params.update(request=self.request,
                          readiness=lambda request: self.ready,
                          gate=self.fake_gate, handoff=self.fake_handoff)
        params.update(options)
        self.app = make_app(**params)

    def fake_gate(self, request):
        self.calls.append(("gate", request))
        return InstallClaim("fake-operation", request.artifact_sha256,
                            request.authorization_id, True, True)

    def fake_handoff(self, claim, domain, telegram, ton):
        self.calls.append(("handoff", claim, domain, telegram, ton))
        return "accepted"

    def call(self, path="/setup", method="GET", fields=None, cookie="",
             origin=None, scheme="https", host="setup.example.invalid",
             query="", raw=None,
             content_type="application/x-www-form-urlencoded"):
        body = raw if raw is not None else (
            urlencode(fields or {}).encode("ascii"))
        env = {"REQUEST_METHOD": method, "PATH_INFO": path,
               "wsgi.url_scheme": scheme, "HTTP_HOST": host,
               "HTTP_ORIGIN": self.origin if origin is None else origin,
               "HTTP_COOKIE": cookie, "CONTENT_LENGTH": str(len(body)),
               "CONTENT_TYPE": content_type, "QUERY_STRING": query,
               "wsgi.input": io.BytesIO(body)}
        captured = []
        output = b"".join(self.app(env,
            lambda status, headers: captured.extend([status, dict(headers)])))
        return captured[0], captured[1], output

    def auth(self):
        status, headers, _ = self.call("/setup/auth", "POST",
                                      {"code": self.code})
        self.assertEqual(status, "303 See Other")
        settings = headers["Set-Cookie"]
        for attribute in ("Secure", "HttpOnly", "SameSite=Strict",
                          "Path=/", COOKIE):
            self.assertIn(attribute, settings)
        return settings.split(";", 1)[0]

    def session(self):
        cookie = self.auth()
        status, headers, page = self.call(cookie=cookie)
        self.assertEqual(status, "200 OK")
        self.assertIn("no-store", headers["Cache-Control"])
        self.assertIn("frame-ancestors 'none'",
                      headers["Content-Security-Policy"])
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        csr = re.search(rb'name="csrf" value="([^"]+)"', page).group(1)
        self.assertEqual(sum(1 for tag in re.findall(rb"<input[^>]+>", page)
                             if b'type="hidden"' not in tag), 3)
        self.assertEqual(page.count(b'type="password"'), 2)
        self.assertIn(b"@efhc_bot", page)
        self.assertNotIn(b"disabled", b"".join(
            re.findall(rb"<input[^>]+>", page)))
        return cookie, csr.decode("ascii")

    def submit(self, cookie, csrf, fields=FIXTURE):
        return self.call("/setup/validate", "POST",
                         dict(fields, csrf=csrf), cookie)

    def test_synthetic_happy_path_one_shot(self):
        self.create()
        cookie, csrf = self.session()
        status, headers, page = self.submit(cookie, csrf)
        self.assertEqual(status, "200 OK")
        self.assertIn("не запускалась".encode(), page)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(self.submit(cookie, csrf)[0], "403 Forbidden")
        self.assertEqual(self.call("/setup/auth", "POST",
                                  {"code": self.code})[0], "410 Gone")
        self.assertEqual(self.calls, [])

    def test_synthetic_rejects_nonfixtures_without_echo(self):
        self.create()
        cookie, csrf = self.session()
        wrong = dict(FIXTURE, ton="SYNTHETIC_OTHER_VALUE")
        status, _, page = self.submit(cookie, csrf, wrong)
        self.assertEqual(status, "400 Bad Request")
        self.assertNotIn(wrong["ton"].encode(), page)
        self.assertEqual(self.calls, [])

    def test_tls_origin_host_queries_and_body(self):
        self.create()
        for kwargs in (dict(scheme="http"), dict(host="bad.invalid"),
                       dict(query="code=DO_NOT_USE")):
            self.assertEqual(self.call(**kwargs)[0], "400 Bad Request")
        for kwargs in (dict(origin="https://bad.invalid"),
                       dict(raw=b"x" * 2049), dict(raw=b"code=a&code=b"),
                       dict(content_type="application/json")):
            self.assertEqual(self.call("/setup/auth", "POST",
                             fields={"code": self.code}, **kwargs)[0],
                             "400 Bad Request")
        self.assertEqual(self.call("/setup/install", "POST")[0],
                         "404 Not Found")

    def test_logo_and_style_policy(self):
        import hashlib
        import base64
        self.create()
        status, headers, logo = self.call("/setup/logo.svg")
        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Type"], "image/svg+xml")
        self.assertEqual(hashlib.sha1(
            ("blob %d\0" % len(logo)).encode() + logo).hexdigest(),
            "2e65d6a7a3e548c097cea6ad4483d7e1a858bd82")
        cookie, _ = self.session()
        _, headers, page = self.call(cookie=cookie)
        css = re.search(rb"<style>(.*?)</style>", page, re.S).group(1)
        digest = base64.b64encode(hashlib.sha256(css).digest()).decode()
        self.assertIn("'sha256-" + digest + "'",
                      headers["Content-Security-Policy"])
        self.assertNotIn(b"<script", page)

    def test_pre_authenticated_owner_link_has_only_three_fields(self):
        self.create(owner_session=lambda env: env.get("trusted_context") is True)
        # No such trusted server-side context exists in a plain request.
        self.assertIn(b'name="code"', self.call()[2])
        self.create(owner_session=lambda _: True)
        status, headers, _ = self.call()
        self.assertEqual(status, "303 See Other")
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        status, _, page = self.call(cookie=cookie)
        self.assertEqual(status, "200 OK")
        self.assertNotIn(b'name="code"', page)
        self.assertEqual(len([tag for tag in re.findall(rb"<input[^>]+>", page)
                              if b'type="hidden"' not in tag]), 3)
        self.assertEqual(self.call("/setup/auth", "POST",
                                  {"code": self.code})[0], "410 Gone")

    def test_missing_and_wrong_csrf(self):
        self.create()
        cookie, csrf = self.session()
        self.assertEqual(self.submit("", csrf)[0], "403 Forbidden")
        self.assertEqual(self.submit(cookie, "wrong")[0], "403 Forbidden")
        self.assertEqual(self.submit(cookie, csrf)[0], "200 OK")

    def test_access_code_ttl_and_limit(self):
        self.create()
        for _ in range(5):
            self.assertEqual(self.call("/setup/auth", "POST",
                           {"code": "wrong"})[0], "403 Forbidden")
        self.assertEqual(self.call("/setup/auth", "POST",
                           {"code": self.code})[0], "410 Gone")
        self.create()
        self.time += 601
        self.assertEqual(self.call("/setup/auth", "POST",
                           {"code": self.code})[0], "410 Gone")

    def test_session_expiry(self):
        self.create()
        cookie, csrf = self.session()
        self.time += 601
        self.assertEqual(self.submit(cookie, csrf)[0], "403 Forbidden")

    def test_injected_handoff_only_after_qualified_claim(self):
        self.create(real=True)
        cookie, csrf = self.session()
        self.assertEqual(self.calls, [])
        status, _, body = self.submit(cookie, csrf)
        self.assertEqual(status, "202 Accepted")
        self.assertEqual([c[0] for c in self.calls], ["gate", "handoff"])
        self.assertEqual(self.calls[1][2:],
                         tuple(FIXTURE[x] for x in
                               ("domain", "telegram", "ton")))
        for secret in FIXTURE.values():
            self.assertNotIn(secret.encode(), body)
        self.assertEqual(self.submit(cookie, csrf)[0], "403 Forbidden")

    def test_unsupported_activation_refused(self):
        for kwargs in (dict(request=self.request),
                       dict(request=InstallRequest("wrong", "id"),
                            readiness=lambda _: True, gate=self.fake_gate,
                            handoff=self.fake_handoff)):
            with self.assertRaises(ValueError):
                self.create(**kwargs)

    def test_not_ready_does_not_show_form_or_call_gate(self):
        self.create(real=True)
        self.ready = False
        cookie = self.auth()
        self.assertEqual(self.call(cookie=cookie)[0], "409 Conflict")
        self.assertEqual(self.calls, [])

    def test_readiness_lost_after_render(self):
        self.create(real=True)
        cookie, csrf = self.session()
        self.ready = False
        self.assertEqual(self.submit(cookie, csrf)[0], "409 Conflict")
        self.assertEqual(self.calls, [])

    def test_mismatched_artifact_or_owner_refuses_handoff(self):
        for sha, owner, signed, approved in (
            ("b" * 64, self.request.authorization_id, True, True),
            (self.request.artifact_sha256, "other", True, True),
            (self.request.artifact_sha256, self.request.authorization_id,
             False, True),
            (self.request.artifact_sha256, self.request.authorization_id,
             True, False),
        ):
            self.create(real=True, gate=lambda _: InstallClaim(
                "fake-op", sha, owner, signed, approved))
            cookie, csrf = self.session()
            self.assertEqual(self.submit(cookie, csrf)[0], "409 Conflict")
        self.assertEqual(self.calls, [])

    def test_handoff_error_sanitized_no_replay(self):
        def fail(*args):
            raise RuntimeError("SYNTHETIC_SECRET_NOT_IN_RESPONSE")
        self.create(real=True, handoff=fail)
        cookie, csrf = self.session()
        status, _, body = self.submit(cookie, csrf)
        self.assertEqual(status, "503 Service Unavailable")
        self.assertNotIn(b"SYNTHETIC_SECRET", body)
        self.assertEqual(self.submit(cookie, csrf)[0], "403 Forbidden")

    def test_domain_shape_and_protocol_input(self):
        self.assertTrue(input_shape(FIXTURE))
        for domain in ("https://a.invalid", "api.a.invalid", "1.2.3.4",
                       "a.invalid/path", "a..invalid", "a.invalid:443"):
            self.assertFalse(input_shape(dict(FIXTURE, domain=domain)))


if __name__ == "__main__":
    unittest.main()
