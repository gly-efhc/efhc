from unittest import TestCase
from unittest.mock import MagicMock, patch

from bridge.backup_delivery import FIXTURE, DeliveryUnavailable
from bridge.library_transfer import put_bytes, receive_fixture


class LibraryTransferTest(TestCase):
    def test_only_fixed_https_capability_and_expected_headers(self):
        headers = {"Content-Type": "text/plain",
                   "x-ms-blob-content-type": "text/plain",
                   "x-ms-blob-type": "BlockBlob",
                   "x-ms-version": "2024-01-01"}
        with patch("bridge.library_transfer.urllib.request.build_opener") as build:
            response = MagicMock()
            response.__enter__.return_value.status = 201
            build.return_value.open.return_value = response
            put_bytes(FIXTURE, "text/plain",
                      "https://fixture.oaiusercontent.com/blob?fixture=1", headers)
            request = build.return_value.open.call_args.args[0]
            self.assertEqual(request.method, "PUT")
            self.assertEqual(request.data, FIXTURE)
            for url in ("http://fixture.oaiusercontent.com/blob?fixture=1",
                        "https://foreign.invalid/blob?fixture=1"):
                with self.assertRaises(DeliveryUnavailable):
                    put_bytes(FIXTURE, "text/plain", url, headers)
            self.assertEqual(build.return_value.open.call_count, 1)

    def test_receive_only_exact_harmless_fixture(self):
        url = "https://chatgpt.com/backend-api/estuary/public_content/enc/fixture"
        with patch("bridge.library_transfer.urllib.request.build_opener") as build:
            response = MagicMock()
            response.__enter__.return_value.status = 200
            response.__enter__.return_value.read.return_value = FIXTURE
            build.return_value.open.return_value = response
            receive_fixture(url)
            request = build.return_value.open.call_args.args[0]
            self.assertEqual(request.method, "GET")
            self.assertEqual(response.__enter__.return_value.read.call_args.args,
                             (len(FIXTURE) + 1,))
            for invalid in (url.replace("https:", "http:"), url + "?x=1",
                            url.replace("chatgpt.com", "foreign.invalid")):
                with self.assertRaises(DeliveryUnavailable):
                    receive_fixture(invalid)
            response.__enter__.return_value.read.return_value = FIXTURE + b"x"
            with self.assertRaises(DeliveryUnavailable):
                receive_fixture(url)
            self.assertEqual(build.return_value.open.call_count, 2)
