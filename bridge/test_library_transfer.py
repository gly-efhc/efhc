from unittest import TestCase
from unittest.mock import MagicMock, patch

from bridge.backup_delivery import FIXTURE, DeliveryUnavailable
from bridge.library_transfer import put_bytes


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
