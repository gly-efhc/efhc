"""HTTPS-only isolated setup routes on the existing quiet Bridge listener."""
import io
import json
import re
from http.server import BaseHTTPRequestHandler

from .release_setup.setup import SetupCandidate
from .release_setup_bootstrap import ORIGIN

HOST = ORIGIN.split("://", 1)[1]


def handler(owner, fixture):
    class SetupHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "EFHC-Setup/1"
        sys_version = ""

        def setup(self):
            self.request.settimeout(15)
            super().setup()

        def log_message(self, *_):
            pass

        def send_error(self, code, message=None, explain=None):
            self.respond(code, b"Request unavailable")

        def respond(self, code, data, headers=()):
            self.send_response(code)
            self.send_header("Connection", "close")
            for key, value in headers:
                if key.lower() not in {"connection", "content-length"}:
                    self.send_header(key, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True

        def dispatch(self):
            if self.path == "/health" and self.command == "GET":
                return self.respond(200, b'{"status":"ok"}',
                                    [("Content-Type", "application/json")])
            if self.headers.get_all("Host", []) != [HOST]:
                return self.respond(400, b"Request unavailable")
            # Trusted Render HTTPS ingress only. Direct HTTP is refused.
            if self.headers.get_all("X-Forwarded-Proto", []) != ["https"]:
                return self.respond(400, b"HTTPS required")
            if "?" in self.path:
                return self.respond(400, b"Request unavailable")
            synthetic = self.path in {
                "/setup-proof", "/setup-proof/auth", "/setup-proof/validate",
                "/setup-proof/logo.svg",
            }
            prefix = "/setup-proof" if synthetic else "/setup"
            if self.path not in {prefix, prefix + "/auth", prefix + "/validate",
                                 prefix + "/logo.svg"}:
                return self.respond(404, b"Not found")
            selected = fixture if synthetic else owner
            body = b""
            content_type = ""
            if self.command == "POST":
                lengths = self.headers.get_all("Content-Length", [])
                types = self.headers.get_all("Content-Type", [])
                if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,4}", lengths[0])
                        or not 0 < int(lengths[0]) <= 2048
                        or self.headers.get_all("Transfer-Encoding", [])
                        or types != ["application/x-www-form-urlencoded"]):
                    return self.respond(400, b"Request unavailable")
                content_type = types[0]
                body = self.rfile.read(int(lengths[0]))
                if len(body) != int(lengths[0]):
                    return self.respond(400, b"Request unavailable")
            origins = self.headers.get_all("Origin", [])
            cookies = self.headers.get_all("Cookie", [])
            if len(origins) > 1 or len(cookies) > 1:
                return self.respond(400, b"Request unavailable")
            cookie = cookies[0] if cookies else ""
            if synthetic:
                cookie = cookie.replace("__Host-efhc_fixture=",
                                        "__Host-efhc_setup=")
            env = {
                "REQUEST_METHOD": self.command,
                "PATH_INFO": self.path.replace(prefix, "/setup", 1),
                "QUERY_STRING": "", "HTTP_HOST": HOST,
                "HTTP_ORIGIN": origins[0] if origins else "",
                "HTTP_COOKIE": cookie, "CONTENT_LENGTH": str(len(body)),
                "CONTENT_TYPE": content_type, "wsgi.input": io.BytesIO(body),
                "wsgi.url_scheme": "https",
            }
            response = []
            output = b"".join(selected(env, lambda status, headers:
                                          response.extend([status, headers])))
            headers = response[1]
            if synthetic:
                output = output.replace(b'"/setup', b'"/setup-proof')
                headers = [(k, v.replace("__Host-efhc_setup=",
                                         "__Host-efhc_fixture=")
                            if k == "Set-Cookie" else
                            "/setup-proof" if k == "Location" else v)
                           for k, v in headers]
            self.respond(int(response[0].split(" ", 1)[0]), output, headers)

        def do_GET(self):
            self.dispatch()

        def do_POST(self):
            self.dispatch()

    return SetupHandler


def fixture_handler(owner, probe_digest):
    fixture = SetupCandidate.from_public_tree(origin=ORIGIN,
                                               access_code_digest=probe_digest)
    return handler(owner, fixture)
