"""Isolated setup handler; no production adapter is included or activated."""
import base64
import hashlib
import hmac
import html
import re
import secrets
import threading
import time
from dataclasses import dataclass
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

PREFIX = "/setup"
COOKIE = "__Host-efhc_setup"
FIXTURE = {
    "domain": "example.invalid",
    "telegram": "000000000:EFHC_SYNTHETIC_TEST_ONLY",
    "ton": "EFHC_SYNTHETIC_TON_TEST_ONLY",
}
MAX_BODY = 2048
TTL = 600
ATTEMPTS = 5


def same(a, b):
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def csrf_field(token):
    return ('<input type="hidden" name="csrf" value="'
            + html.escape(token, quote=True) + '">')


def domain_shape(value):
    labels = value.split(".")
    return (2 <= len(labels) <= 20 and len(value) <= 253
            and value == value.lower()
            and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
                                 label) for label in labels)
            and not labels[-1].isdigit()
            and not value.startswith("api."))


def input_shape(fields):
    """Check syntax; canonical VPS checks still apply."""
    if set(fields) != set(FIXTURE):
        return False
    if not domain_shape(fields["domain"]):
        return False
    if not re.fullmatch(r"[0-9]{1,20}:[A-Za-z0-9_-]{20,108}",
                        fields["telegram"]):
        return False
    if not re.fullmatch(r"[!-~]{1,128}", fields["ton"]):
        return False
    return True


def synthetic_values(fields):
    return input_shape(fields) and all(same(fields[key], value)
               for key, value in FIXTURE.items())


@dataclass(frozen=True)
class InstallClaim:
    """Returned by trusted durable authority after verifying SFX and OWNER."""
    operation_id: str
    artifact_sha256: str
    authorization_id: str
    signed_and_pinned: bool
    owner_approved: bool


@dataclass(frozen=True)
class InstallRequest:
    """Pinned metadata from trusted operator, never browser."""
    artifact_sha256: str
    authorization_id: str


class SetupCandidate:
    """Synthetic by default; live handoff needs injected verified authority."""

    def __init__(self, *, origin, preview, logo, access_code=None,
                 access_code_digest=None,
                 now=time.monotonic, request=None, readiness=None,
                 gate=None, handoff=None, owner_session=None, redeem=None):
        parsed = urlsplit(origin)
        if (parsed.scheme != "https" or not parsed.netloc
                or parsed.path or parsed.query or parsed.fragment
                or parsed.username or parsed.password):
            raise ValueError("Explicit HTTPS origin required")
        if (access_code is None) == (access_code_digest is None):
            raise ValueError("One access code source required")
        if access_code is not None and not re.fullmatch(
                r"[A-Za-z0-9_-]{32,128}", access_code):
            raise ValueError("Use a generated isolated test access code")
        if access_code_digest is not None and not re.fullmatch(
                r"[a-f0-9]{64}", access_code_digest):
            raise ValueError("One pinned access code hash required")
        if any(x is not None for x in (request, readiness, gate, handoff)):
            if (not isinstance(request, InstallRequest)
                    or not re.fullmatch(r"[a-f0-9]{64}",
                                        request.artifact_sha256)
                    or not request.authorization_id
                    or not callable(readiness)
                    or not callable(gate) or not callable(handoff)):
                raise ValueError("Pinned authorization and handoff required")
        if owner_session is not None and not callable(owner_session):
            raise ValueError("Trusted owner session adapter required")
        self.owner_session = owner_session
        if redeem is not None and not callable(redeem):
            raise ValueError("Trusted one-use redemption adapter required")
        self.redeem = redeem
        self.install_request = request
        self.readiness = readiness
        self.gate = gate
        self.handoff = handoff
        self.origin = origin
        self.host = parsed.netloc
        self.access_code_hash = (hashlib.sha256(
            access_code.encode("ascii")).digest() if access_code is not None
            else bytes.fromhex(access_code_digest))
        self.valid_until = now() + TTL
        self.now = now
        self.lock = threading.Lock()
        self.attempts = 0
        self.session = None
        self.logo = logo
        self.preview = preview
        css = re.search(r"<style>(.*?)</style>", preview, re.S)
        if not css:
            raise ValueError("Approved preview stylesheet missing")
        digest = base64.b64encode(hashlib.sha256(
            css.group(1).encode("utf-8")).digest()).decode("ascii")
        self.csp = (
            "default-src 'none'; style-src 'sha256-" + digest + "'; "
            "img-src 'self'; form-action 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; object-src 'none'; connect-src 'none'"
        )

    @classmethod
    def from_public_tree(cls, **options):
        base = Path(__file__).resolve().parents[1]
        preview = (base / "release_setup" / "index.html").read_text("utf-8")
        logo = (base.parent / "frontend/public/assets/efhc/canon/"
                "efhc_logo_canon.svg").read_bytes()
        git_blob = hashlib.sha1(
            ("blob %d\0" % len(logo)).encode() + logo).hexdigest()
        if git_blob != "2e65d6a7a3e548c097cea6ad4483d7e1a858bd82":
            raise ValueError("Approved logo changed")
        return cls(preview=preview, logo=logo, **options)

    def render(self, status, notice, panel):
        page = re.sub(r'<meta http-equiv="Content-Security-Policy".*?>',
                      "", self.preview, count=1, flags=re.S)
        page = page.replace(
            "../../frontend/public/assets/efhc/canon/efhc_logo_canon.svg",
            PREFIX + "/logo.svg")
        page = page.replace("Предпросмотр", status)
        if self.install_request is None:
            page = page.replace(
                "Укажите данные проекта для установки приложения.",
                "Тестовая проверка. Не вводите настоящие ключи.")
        page = re.sub(r'<section class="setup".*?</section>',
                      lambda _: panel, page, count=1, flags=re.S)
        return page.replace("Ввод данных пока недоступен.", notice)

    def ready(self):
        if self.install_request is None:
            return True
        try:
            return self.readiness(self.install_request) is True
        except Exception:
            return False

    def mode(self):
        return "TEST" if self.install_request is None else "Настройка"

    def login_page(self, notice="Одноразовый доступ OWNER."):
        panel = (
            '<section class="setup"><form method="post" '
            'action="/setup/auth" autocomplete="off">'
            '<label for="code">Код доступа</label>'
            '<input id="code" name="code" type="password" required '
            'maxlength="128" autocomplete="off" spellcheck="false">'
            '<button type="submit">Продолжить</button>'
            '</form></section>'
        )
        return self.render(self.mode(), notice, panel)

    def setup_page(self, csrf):
        section = re.search(r'<section class="setup".*?</section>',
                            self.preview, re.S).group()
        section = section.replace("disabled", "")
        section = section.replace('<input id="domain"', '<input id="domain" '
                                  'name="domain" required maxlength="253" '
                                  'autocapitalize="none"')
        section = section.replace('<input id="telegram"',
                                  '<input id="telegram" name="telegram" '
                                  'required maxlength="128"')
        section = section.replace('<input id="ton"', '<input id="ton" '
                                  'name="ton" required maxlength="128"')
        section = section.replace("example.org", "example.invalid")
        section = section.replace("Telegram Bot Token",
                                  "Telegram Bot Token · @efhc_bot")
        section = section.replace('type="button"', 'type="submit"')
        if self.install_request is None:
            section = section.replace("Проверить и установить", "Проверить")
        else:
            section = section.replace("Проверить и установить",
                                      "Проверить и подготовить")
        section = section.replace('</section>', '</form></section>')
        pos = section.index(">")
        section = (section[:pos + 1]
                   + '<form method="post" action="/setup/validate" '
                   'autocomplete="off">' + csrf_field(csrf)
                   + section[pos + 1:])
        notice = ("Установка недоступна в этом режиме."
                  if self.install_request is None else "Доступ только OWNER.")
        return self.render(self.mode(), notice, section)

    def finished(self):
        return self.render("TEST", "Настоящие данные не принимались.",
                           '<section class="setup">Проверка завершена. '
                           'Установка не запускалась.</section>')

    def response(self, start, status, body="", extra=(),
                 mime="text/html; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        headers = [
            ("Content-Type", mime),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store, private, max-age=0"),
            ("Pragma", "no-cache"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", self.csp),
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Strict-Transport-Security", "max-age=31536000"),
            ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
        ]
        start(status, headers + list(extra))
        return [body]

    def issue_session(self):
        self.access_code_hash = None
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        self.session = (token, csrf, self.now() + TTL)
        return (("Location", PREFIX),
                ("Set-Cookie", self.session_cookie(token)))

    def session_cookie(self, token, max_age=TTL):
        return (COOKIE + "=" + token + "; Path=/; Max-Age="
                + str(max_age) + "; Secure; HttpOnly; SameSite=Strict")

    def valid_session(self, environ):
        if self.session is None or self.now() >= self.session[2]:
            self.session = None
            return False
        try:
            jar = SimpleCookie(environ.get("HTTP_COOKIE", ""))
            token = jar[COOKIE].value
            return same(token, self.session[0])
        except (CookieError, KeyError, ValueError, TypeError):
            return False

    def request_fields(self, environ):
        if (environ.get("HTTP_ORIGIN") != self.origin
                or environ.get("CONTENT_TYPE") !=
                "application/x-www-form-urlencoded"):
            return None
        try:
            n = int(environ.get("CONTENT_LENGTH", ""))
            if not 1 <= n <= MAX_BODY:
                return None
            data = environ["wsgi.input"].read(n)
            if len(data) != n:
                return None
            pairs = parse_qs(data.decode("ascii"), strict_parsing=True,
                             keep_blank_values=True, errors="strict",
                             max_num_fields=4)
            if any(len(values) != 1 for values in pairs.values()):
                return None
            return {key: values[0] for key, values in pairs.items()}
        except (KeyError, UnicodeError, ValueError, TypeError, OSError):
            return None

    def __call__(self, env, start):
        def reply(status, body="", extra=(), **kw):
            return self.response(start, status, body, extra, **kw)
        if (env.get("wsgi.url_scheme") != "https"
                or env.get("HTTP_HOST") != self.host
                or env.get("QUERY_STRING")):
            return reply("400 Bad Request", "Недопустимый запрос.")
        method = env.get("REQUEST_METHOD")
        path = env.get("PATH_INFO")
        if path == PREFIX + "/logo.svg" and method == "GET":
            return reply("200 OK", self.logo, mime="image/svg+xml")
        with self.lock:
            if method == "GET" and path == PREFIX:
                if self.valid_session(env):
                    if not self.ready():
                        return reply("409 Conflict",
                                     "Установка пока недоступна.")
                    return reply("200 OK", self.setup_page(self.session[1]))
                if (self.access_code_hash is None
                        or self.now() >= self.valid_until
                        or self.attempts >= ATTEMPTS):
                    return reply("410 Gone", "Сеанс недоступен.")
                if self.owner_session is not None:
                    # Only a trusted server-side same-origin OWNER session
                    # adapter may authenticate a browser without access code.
                    # Never accept bearer credentials from query/fragment.
                    try:
                        trusted = self.owner_session(env) is True
                    except Exception:
                        trusted = False
                    if trusted and self.ready():
                        if self.redeem is not None:
                            try:
                                trusted = self.redeem() is True
                            except Exception:
                                trusted = False
                        if trusted:
                            return reply("303 See Other",
                                         extra=self.issue_session())
                return reply("200 OK", self.login_page())
            if method != "POST" or path not in (
                    PREFIX + "/auth", PREFIX + "/validate"):
                return reply("404 Not Found", "Страница не найдена.")
            fields = self.request_fields(env)
            if fields is None:
                return reply("400 Bad Request", "Недопустимый запрос.")
            if path == PREFIX + "/auth":
                if (self.access_code_hash is None
                        or self.now() >= self.valid_until
                        or self.attempts >= ATTEMPTS):
                    return reply("410 Gone", "Сеанс недоступен.")
                self.attempts += 1
                if set(fields) != {"code"} or not hmac.compare_digest(
                    hashlib.sha256(fields.get("code", "").encode()).digest(),
                    self.access_code_hash
                ):
                    return reply("403 Forbidden", self.login_page(
                        "Код недействителен."))
                if self.redeem is not None:
                    try:
                        redeemed = self.redeem() is True
                    except Exception:
                        redeemed = False
                    if not redeemed:
                        return reply("409 Conflict", "Сеанс недоступен.")
                return reply("303 See Other", extra=self.issue_session())
            if not self.valid_session(env):
                return reply("403 Forbidden", "Сеанс недоступен.")
            if not same(fields.pop("csrf", ""), self.session[1]):
                return reply("403 Forbidden", "Недопустимый запрос.")
            # An authenticated, CSRF-qualified submit consumes the session,
            # regardless of validation result; do not echo or preserve values.
            self.session = None
            expire = (("Set-Cookie", self.session_cookie("", 0)),)
            if self.install_request is not None:
                if not self.ready():
                    fields.clear()
                    return reply("409 Conflict",
                                 "Установка пока недоступна.", expire)
                if not input_shape(fields):
                    fields.clear()
                    return reply("400 Bad Request",
                                 "Проверьте данные.", expire)
                claim = None
                try:
                    # Gate MUST atomically reserve the durable operation and
                    # verify signed artifact, exact hash, pinned VPS and
                    # recorded OWNER permission before returning.
                    claim = self.gate(self.install_request)
                    if (not isinstance(claim, InstallClaim)
                            or not claim.operation_id
                            or claim.artifact_sha256 !=
                            self.install_request.artifact_sha256
                            or claim.authorization_id !=
                            self.install_request.authorization_id
                            or claim.signed_and_pinned is not True
                            or claim.owner_approved is not True):
                        return reply("409 Conflict",
                                     "Установка пока недоступна.", expire)
                    # Fixed adapter only; it accepts three fields over pinned
                    # SSH stdin; no arbitrary command or path from browser.
                    result = self.handoff(
                        claim, fields["domain"], fields["telegram"],
                        fields["ton"])
                    if result != "accepted":
                        return reply("503 Service Unavailable",
                                     "Проверьте статус установки.", expire)
                    return reply("202 Accepted",
                                 "Данные приняты. Ожидается установка.", expire)
                except Exception:
                    # Never expose/log exception details: may contain secrets.
                    return reply("503 Service Unavailable",
                                 "Проверьте статус установки.", expire)
                finally:
                    fields.clear()
            valid = synthetic_values(fields)
            fields.clear()
            if not valid:
                return reply("400 Bad Request",
                             "Требуются только синтетические данные TEST.",
                             expire)
            return reply("200 OK", self.finished(), expire)
