"""Offline tests for the deliberately inert OWNER setup preview."""
import hashlib
import html.parser
import re
import unittest
from pathlib import Path


class PreviewParser(html.parser.HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.elements = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def find(self, tag):
        return [attrs for name, attrs in self.elements if name == tag]


PREVIEW = Path(__file__).resolve().with_name("index.html")
LOGO = "../../frontend/public/assets/efhc/canon/efhc_logo_canon.svg"


class PreviewContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = PREVIEW.read_text(encoding="utf-8")
        cls.parsed = PreviewParser(cls.source)
        cls.logo = (PREVIEW.parent / LOGO).read_bytes()

    def test_only_three_disabled_fields_and_single_disabled_action(self):
        fields = self.parsed.find("input")
        self.assertEqual([(f["id"], f["type"]) for f in fields], [
            ("domain", "text"), ("telegram", "password"), ("ton", "password")
        ])
        for field in fields:
            self.assertIn("disabled", field)
            self.assertEqual(field["autocomplete"], "off")
            self.assertNotIn("name", field)
            self.assertNotIn("value", field)
        self.assertEqual(self.parsed.find("button"), [
            {"type": "button", "disabled": None}
        ])
        self.assertIn("Проверить и установить", self.source)
        self.assertEqual([f["for"] for f in self.parsed.find("label")],
                         ["domain", "telegram", "ton"])

    def test_inert_no_credential_transport_or_storage(self):
        for tag in ("form", "script", "iframe", "object", "embed", "a",
                    "textarea", "select", "link"):
            self.assertFalse(self.parsed.find(tag), tag)
        forbidden_attrs = {"action", "formaction", "href", "target"}
        for tag, attrs in self.parsed.elements:
            self.assertTrue(forbidden_attrs.isdisjoint(attrs), tag)
            self.assertFalse(any(k.startswith("on") for k in attrs), tag)
            if tag != "img":
                self.assertNotIn("src", attrs)
        self.assertNotRegex(self.source, r"(?i)\b(?:localStorage|sessionStorage|"
                                         r"indexedDB|fetch|XMLHttpRequest|analytics)\b")
        self.assertNotRegex(self.source, r"(?i)\burl\s*\(")
        self.assertFalse(re.search(r"https?://", self.source))
        policies = [entry["content"] for entry in self.parsed.find("meta")
                    if entry.get("http-equiv") == "Content-Security-Policy"]
        self.assertEqual(len(policies), 1)
        for directive in ("default-src 'none'", "connect-src 'none'",
                          "form-action 'none'", "base-uri 'none'", "img-src 'self'"):
            self.assertIn(directive, policies[0])

    def test_canonical_logo_and_mobile_style(self):
        images = self.parsed.find("img")
        self.assertEqual([i["src"] for i in images], [LOGO])
        git_header = ("blob %d\0" % len(self.logo)).encode()
        self.assertEqual(hashlib.sha1(git_header + self.logo).hexdigest(),
                         "2e65d6a7a3e548c097cea6ad4483d7e1a858bd82")
        self.assertIn("#0a0a0f", self.source)
        self.assertIn("#A78BFA", self.source)
        self.assertIn('Arial, "Helvetica Neue", Helvetica, sans-serif', self.source)
        self.assertIn("width=device-width", self.source)
        self.assertIn("max-width: 456px", self.source)
        self.assertIn("min-height: 52px", self.source)
        self.assertIn("font-size: 16px", self.source)
        self.assertIn("Предпросмотр", self.source)
        self.assertIn("Ввод данных пока недоступен", self.source)


if __name__ == "__main__":
    unittest.main()
