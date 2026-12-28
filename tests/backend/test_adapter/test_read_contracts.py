"""Execute the actual read handlers without database writes or network access."""
from __future__ import annotations
import ast
import asyncio
import os
import re
import unittest
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(os.environ.get('EFHC_READ_CONTRACT_ROOT', Path(__file__).resolve().parents[3] / 'backend/app/routes'))

def handler(filename, name, values):
    tree = ast.parse((ROOT / filename).read_text())
    fn = next(n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    fn.decorator_list = []
    fn.args.defaults = [ast.Constant(None) for _ in fn.args.defaults]
    fn.args.kw_defaults = [ast.Constant(None) if v is not None else None for v in fn.args.kw_defaults]
    module = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), fn], type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, str(ROOT / filename), 'exec'), values)
    return values[name]

def d8(value):
    return Decimal(value).quantize(Decimal('0.00000001'))

class DTO:
    @staticmethod
    def model_validate(payload):
        # The published React contract requires fixed notation, never 0E-8.
        fields = ['bonus_balance', 'referrals_bonus_total', 'unit_bonus_per_active',
                  'full_cycle_direct_bonus', 'full_cycle_level_bonus', 'full_cycle_total_bonus']
        for field in fields:
            if not re.fullmatch(r'^-?\d+(?:\.\d{1,8})?$', payload[field]):
                raise ValueError(f'invalid D8 wire field: {field}')
        return payload

@dataclass
class Summary:
    active_count: int
    total_generated_by_panels: Decimal
    nearest_expire_at: datetime | None

class ReadContracts(unittest.IsolatedAsyncioTestCase):
    async def test_panels_summary_accepts_real_service_dataclass(self):
        expiry = datetime(2027, 1, 1, tzinfo=timezone.utc)
        async def service(*args, **kwargs):
            return Summary(2, Decimal('9007199254740993.12345678'), expiry)
        fn = handler('user_routes.py', 'get_my_panels_summary', {
            'svc_panels_summary': service, 'PanelsSummaryOut': lambda **kw: kw, 'd8': d8,
        })
        out = await fn(None, SimpleNamespace(global_id='0000000088'))
        self.assertEqual(out['active_count'], 2)
        self.assertEqual(out['total_generated_by_panels'], '9007199254740993.12345678')
        self.assertEqual(out['nearest_expire_at'], expiry.isoformat())

    async def test_empty_panels_preserve_fixed_zero(self):
        async def service(*args, **kwargs):
            return Summary(0, Decimal('0E-8'), None)
        fn = handler('user_routes.py', 'get_my_panels_summary', {
            'svc_panels_summary': service, 'PanelsSummaryOut': lambda **kw: kw, 'd8': d8,
        })
        out = await fn(None, SimpleNamespace(global_id='0000000088'))
        self.assertEqual(out['total_generated_by_panels'], '0.00000000')
        self.assertIsNone(out['nearest_expire_at'])

    async def test_referrals_zero_matches_react_contract_and_etag(self):
        step = SimpleNamespace(level=0, required_active=0, level_bonus=Decimal(0),
            direct_bonus_total=Decimal(0), cumulative_level_bonus=Decimal(0), cumulative_total_reward=Decimal(0))
        stats = SimpleNamespace(bonus_balance=Decimal('1.10000000'), referrals_bonus_total=Decimal('0E-8'),
            total_referrals=0, active_referrals=0, inactive_referrals=0, level=0, current_level_min=0,
            next_level=1, next_level_min=1, refs_to_next=1, progress=0, unit_bonus_per_active=Decimal('.1'),
            max_active_for_unit_bonus=100, bonus_asset='EFHCb', full_cycle_direct_bonus=Decimal(0),
            full_cycle_level_bonus=Decimal(0), full_cycle_total_bonus=Decimal(0), level_steps=[step],
            referral_code='88', referral_link=None)
        async def service(*args, **kwargs): return stats
        fn = handler('referrals_routes.py', '_stats_response', {
            'get_referrals_page_stats_global': service, 'd8': d8, 'ReferralsStatsOut': DTO,
            '_build_etag': lambda payload: '"exact"', '_etag_matches': lambda given, expected: given == expected,
            '_not_modified': lambda etag: SimpleNamespace(status_code=304, headers={'ETag': etag}),
        })
        response = SimpleNamespace(headers={})
        db = SimpleNamespace(commit=AsyncMock())
        args = dict(owner=SimpleNamespace(global_id='0000000088'), response=response, if_none_match=None, db=db)
        out = await fn(**args)
        db.commit.assert_awaited_once()
        self.assertEqual(out['referrals_bonus_total'], '0.00000000')
        self.assertEqual(out['bonus_balance'], '1.10000000')
        self.assertEqual(out['level_steps'][0]['level_bonus'], '0.00000000')
        self.assertEqual(response.headers['ETag'], '"exact"')
        args['if_none_match'] = '"exact"'
        self.assertEqual((await fn(**args)).status_code, 304)
        self.assertEqual(db.commit.await_count, 2)

def load_export_store():
    import importlib.util
    import sys
    name = "efhc_isolated_profile_history_download"
    spec = importlib.util.spec_from_file_location(
        name, ROOT.parent / "services" / "profile_history_download.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module.ProfileExportDownloadStore


class ProfileExportDownloads(unittest.IsolatedAsyncioTestCase):
    async def test_private_download_grant_allows_bounded_retries_for_both_formats(self):
        from tempfile import TemporaryDirectory
        ProfileExportDownloadStore = load_export_store()
        with TemporaryDirectory() as directory:
            for extension, payload, media in (
                ("csv", b"amount\n100\n", "text/csv"),
                ("xlsx", b"PK\x03\x04test", "application/test"),
            ):
                with self.subTest(extension=extension):
                    path = Path(directory) / f"history.{extension}"
                    path.write_bytes(payload)
                    store = ProfileExportDownloadStore()
                    ticket = store.issue(path, f"EFHC_all_2026-11-27.{extension}", media)
                    self.assertEqual(len(ticket), 43)
                    self.assertIsNone(store.lookup("A" * 43))
                    first = store.lookup(ticket)
                    self.assertEqual(first.size, len(payload))
                    expiry = first.expires_at
                    self.assertIsNotNone(store.lookup(ticket))  # HEAD is non-consuming.
                    for _ in range(3):
                        grant = store.redeem(ticket)
                        self.assertEqual(grant.path.read_bytes(), payload)
                        self.assertEqual(grant.expires_at, expiry)
                    self.assertIsNone(store.redeem(ticket))
                    self.assertIsNone(store.lookup(ticket))
                    store.release(ticket)
                    self.assertFalse(path.exists())

    async def test_actual_download_handler_allows_probe_then_save(self):
        from tempfile import TemporaryDirectory
        ProfileExportDownloadStore = load_export_store()
        class HTTPError(Exception):
            def __init__(self, **kw):
                self.status_code = kw["status_code"]

        with TemporaryDirectory() as directory:
            for extension, payload, media in (
                ("csv", b"amount\\n100\\n", "text/csv"),
                ("xlsx", b"PK\\x03\\x04test", "application/test"),
            ):
                with self.subTest(extension=extension):
                    store = ProfileExportDownloadStore(ttl=0.5)
                    path = Path(directory) / f"history.{extension}"
                    path.write_bytes(payload)
                    claim = SimpleNamespace(global_id=88, claim_id="a"*64, paid=False)
                    ticket = store.issue(path, f"EFHC_all_2026-11-27.{extension}", media, claim=claim)
                    # Real handler and stream. Isolate the persistence boundary here;
                    # the transaction and actual settlement run in PostgreSQL CI.
                    transitions = []
                    async def transition(given, before, after):
                        self.assertIs(given, claim)
                        self.assertEqual(before, transitions[-1][1] if transitions else "pending")
                        transitions.append((before, after))
                        return True

                    # Store cleanup normally invokes the persistence callback.
                    async def release_claim(given):
                        self.assertIs(given, claim)
                    import sys
                    sys.modules[store.__class__.__module__]._release_expired_claim = release_claim
                    values = {
                        "_PROFILE_EXPORT_DOWNLOADS": store, "asyncio": asyncio,
                        "HTTPException": HTTPError,
                        "ExportFile": lambda path, filename, media_type: SimpleNamespace(path=path, filename=filename, media_type=media_type),
                        "Response": lambda **kw: SimpleNamespace(**kw),
                        "StreamingResponse": lambda stream, **kw: SimpleNamespace(stream=stream, **kw),
                        "transition_export_claim": transition,
                    }
                    handler("profile_history_routes.py", "_profile_headers", values)
                    handler("profile_history_routes.py", "_profile_file_response", values)
                    fn = handler("profile_history_routes.py", "profile_history_export_download", values)
                    for _ in range(2):
                        head = await fn(SimpleNamespace(method="HEAD"), ticket)
                        self.assertEqual(head.headers["Content-Length"], str(len(payload)))
                    self.assertEqual(transitions, [])
                    response = await fn(SimpleNamespace(method="GET"), ticket)
                    self.assertEqual(transitions, [("pending", "sending")])
                    self.assertEqual(response.headers["Cache-Control"], "private, no-store")
                    self.assertEqual(response.headers["Content-Type"], media)
                    self.assertEqual(b"".join([chunk async for chunk in response.stream]), payload)
                    self.assertEqual(transitions, [("pending", "sending"), ("sending", "sent")])
                    self.assertFalse(path.exists())
                    with self.assertRaises(HTTPError) as denied:
                        await fn(SimpleNamespace(method="GET"), ticket)
                    self.assertEqual(denied.exception.status_code, 404)
                    await asyncio.sleep(0)

    async def test_expired_download_and_pending_capacity(self):
        from tempfile import TemporaryDirectory
        ProfileExportDownloadStore = load_export_store()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "history.xlsx"
            path.write_bytes(b"test")
            other = Path(directory) / "other.csv"
            other.write_bytes(b"test")
            store = ProfileExportDownloadStore(ttl=0.01, max_entries=1)
            ticket = store.issue(path, "EFHC_all_2026-11-27.xlsx", "application/test")
            with self.assertRaises(ValueError):
                store.issue(other, "EFHC_all_2026-11-27.csv", "text/csv")
            self.assertIsNotNone(store.redeem(ticket))
            await asyncio.sleep(0.04)
            self.assertIsNone(store.lookup(ticket))
            self.assertFalse(path.exists())
            self.assertTrue(other.exists())


if __name__ == '__main__': unittest.main()
