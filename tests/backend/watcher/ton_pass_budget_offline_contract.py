"""Offline contract for the real dependency-free TON pass modules.

Run as an isolated script (python -I ...). Only the top-level app package
initializer is bypassed, because it imports FastAPI. No SDK/network/DB
calls; actual schedule, pagination, address and evidence code is imported.
This is not a substitute for SDK/Watcher/PostgreSQL qualification.
"""
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock

app_path = Path(__file__).resolve().parents[3] / "backend" / "app"
if __name__ == "__main__":
    package = ModuleType("app")
    package.__path__ = [str(app_path)]
    sys.modules["app"] = package

from app.scheduler.ton_provider_schedule import (
    ProviderPassBudget, RequestAdmissionClosed, ProviderProgress,
    PHASE_SEC, PERIOD_SEC, REQUEST_ADMISSION_SEC, PASS_WARNING_SEC, PHASE_RESERVE_SEC,
)
from app.integrations.ton_sdk_provider_pass import run_provider_pass
from app.integrations.ton_sdk_pagination import scan_tonapi, scan_toncenter


class TonPassBudgetOffline(unittest.IsolatedAsyncioTestCase):
    def test_canonical_constants_and_admission(self):
        self.assertEqual((PERIOD_SEC, PHASE_SEC["toncenter"]), (1800, 900))
        self.assertEqual((REQUEST_ADMISSION_SEC, PASS_WARNING_SEC, PHASE_RESERVE_SEC),
                         (780, 840, 120))
        for seconds in (779, 779.999, 780, 781, 840, 841, 900):
            with self.subTest(seconds=seconds):
                budget = ProviderPassBudget(100.0, lambda: 100 + seconds)
                self.assertEqual(budget.admission_open, seconds < 780)
                if seconds >= 780:
                    with self.assertRaises(RequestAdmissionClosed):
                        budget.require_admission()

    async def test_cutoff_before_first_page_is_partial_not_error(self):
        for provider in ("tonapi", "toncenter"):
            with self.subTest(provider=provider):
                fetch = AsyncMock(side_effect=RequestAdmissionClosed())
                if provider == "tonapi":
                    scan = await scan_tonapi(fetch, jetton=False, since_utime=100,
                                             limit=1, max_pages=2)
                else:
                    scan = await scan_toncenter(fetch, jetton=False, start_utime=100,
                                                end_utime=200, limit=1, max_pages=2)
                self.assertFalse(scan.exhausted)
                self.assertEqual(scan.reason, "admission_cutoff")
                self.assertEqual(scan.records, ())
                self.assertIsNone(scan.next_before_lt)

    async def test_tonapi_fixed_window_excludes_future_rows(self):
        fetch = AsyncMock(return_value={"operations": [
            {"lt": 30, "utime": 201}, {"lt": 20, "utime": 200},
            {"lt": 10, "utime": 99}], "next_from": 9})
        scan = await scan_tonapi(fetch, jetton=True, since_utime=100,
                                end_utime=200, limit=3, max_pages=1)
        self.assertEqual(scan.records, ({"lt": 20, "utime": 200},))
        self.assertEqual(scan.next_before_lt, 9)
        self.assertFalse(scan.exhausted)

    async def test_malformed_row_preserves_prior_observation_without_cursor(self):
        for provider in ("tonapi", "toncenter"):
            good = {"lt": 12, "utime": 110, "now": 110, "hash": "a"}
            bad = {"lt": "bad", "utime": 109, "now": 109, "hash": "b"}
            fetch = AsyncMock(return_value={"transactions": [good, bad]})
            if provider == "tonapi":
                scan = await scan_tonapi(fetch, jetton=False, since_utime=100,
                                         end_utime=200, limit=2, max_pages=1)
            else:
                scan = await scan_toncenter(fetch, jetton=False, start_utime=100,
                                            end_utime=200, limit=2, max_pages=1)
            self.assertEqual(scan.records, (good,))
            self.assertEqual(scan.reason, "invalid_row")
            self.assertFalse(scan.exhausted)
            self.assertIsNone(scan.next_before_lt)

    def test_account_chain_window_requires_anchor_and_every_predecessor(self):
        import base64
        from app.integrations.ton_sdk_evidence import account_chain_window
        wallet = "0:" + "a"*64
        h1, h2, h3, h4 = ("11"*32, "22"*32, "33"*32, "44"*32)
        for provider in ("tonapi", "toncenter"):
            def h(v):
                return v if provider == "tonapi" else base64.b64encode(bytes.fromhex(v)).decode()
            def row(identity, lt, ts, prev, prev_lt):
                return {"hash": h(identity), "account": wallet,
                        "lt": lt, "utime" if provider == "tonapi" else "now": ts,
                        "prev_trans_hash": h(prev), "prev_trans_lt": prev_lt,
                        "orig_status": "active"}
            rows = [row(h1, 90, 210, h2, 80), row(h2, 80, 200, h3, 70),
                    row(h3, 70, 100, h4, 60), row(h4, 60, 99, "00"*32, 0)]
            kwargs = dict(account=wallet, anchor_hash=h(h1), anchor_lt=90,
                          snapshot_utime=220, window_start=100, window_end=200)
            self.assertEqual(account_chain_window(provider, rows, **kwargs),
                             (bytes.fromhex(h2), bytes.fromhex(h3)))
            for bad in (rows[:2], [rows[0], rows[2], rows[3]],
                        [rows[0], {**rows[1], "account": "0:"+"b"*64}, *rows[2:]]):
                with self.assertRaises(ValueError):
                    account_chain_window(provider, bad, **kwargs)
            with self.assertRaises(ValueError):
                account_chain_window(provider, rows, **{**kwargs, "snapshot_utime": 200})
            genesis = {**rows[2], "prev_trans_hash": h("00"*32),
                       "prev_trans_lt": 0, "orig_status": "nonexist"}
            self.assertEqual(account_chain_window(provider, [*rows[:2], genesis], **kwargs),
                             (bytes.fromhex(h2), bytes.fromhex(h3)))
            with self.assertRaises(ValueError):
                account_chain_window(provider, [*rows[:2], {**genesis, "orig_status": "active"}], **kwargs)


    def test_external_zero_value_command_does_not_classify_internal_or_unknown(self):
        from app.integrations.ton_sdk_evidence import nondeposit_external_command
        account = "0:"+"a"*64
        msg = {"msg_type":"ext_in_msg","destination":account,"value":0,"bounced":False,"hash":"22"*32}
        for provider in ("tonapi","toncenter"):
            row = {"hash":"11"*32,"lt":10,"account":account,
                   "utime" if provider=="tonapi" else "now":100,"in_msg":msg}
            self.assertEqual(nondeposit_external_command(provider,row,account=account),
                             "external_zero_value_command")
            for change in ({"msg_type":"int_msg"},{"msg_type":None},{"source":"0:"+"b"*64},
                           {"value":1},{"bounced":True}):
                self.assertIsNone(nondeposit_external_command(provider,
                    {**row,"in_msg":{**msg,**change}},account=account))
            self.assertIsNone(nondeposit_external_command(provider,{**row,"in_msg":None},account=account))

    def test_external_command_outgoing_requires_exact_message_identity(self):
        from copy import deepcopy
        from app.integrations.ton_sdk_evidence import external_command_outgoing_evidence
        owner, recipient = ("0:"+c*64 for c in "ab")
        for provider in ("tonapi", "toncenter"):
            msg = {"msg_type":"ext_in_msg","destination":owner,"value":0,
                   "bounced":False,"hash":"22"*32}
            out = {"msg_type":"int_msg","source":owner,"destination":recipient,
                   "bounced":False,"hash":"33"*32,"value":"123","created_lt":11}
            row = {"account":owner,"hash":"11"*32,"lt":10,
                   "utime" if provider=="tonapi" else "now":100,
                   "in_msg":msg,"out_msgs":[out]}
            def page(value):
                return value if provider=="tonapi" else {"transactions":[value]}
            result = external_command_outgoing_evidence(provider,row,page(deepcopy(row)),account=owner)
            self.assertEqual(result, ({"message_hash":"33"*32,"source":owner,
                "destination":recipient,"atomic":123,"created_lt":11},))
            empty = {**row,"out_msgs":[]}
            self.assertEqual(external_command_outgoing_evidence(
                provider,empty,page(empty),account=owner), ())
            for bad in ({**row,"out_msgs":None}, {**row,"out_msgs":[]},
                        {**row,"out_msgs":[out,out]}, {**row,"hash":"44"*32},
                        {**row,"out_msgs":[{**out,"value":124}]},
                        {**row,"out_msgs":[{**out,"msg_type":None}]},
                        {**row,"out_msgs":[{**out,"source":recipient}]}):
                with self.assertRaises(ValueError):
                    external_command_outgoing_evidence(provider,row,page(bad),account=owner)

    def test_tonapi_raw_transaction_header_supplies_authenticated_predecessor(self):
        from hashlib import sha256
        from app.integrations.ton_sdk_evidence import account_predecessor, account_chain_window
        account = "0:" + "a"*64
        def make(lt, timestamp, predecessor, prev_lt, orig="active"):
            bits = (f"{7:04b}" + f"{int('a'*64,16):0256b}" + f"{lt:064b}"
                    + f"{int(predecessor,16):0256b}" + f"{prev_lt:064b}" + f"{timestamp:032b}")
            length = len(bits)
            padded = bits + "1" + "0" * (7 - length % 8)
            cell = bytes((0, length//8+(length+7)//8)) + int(padded,2).to_bytes(len(padded)//8,"big")
            raw = bytes.fromhex("b5ee9c72") + bytes((1,1,1,1,0,len(cell),0)) + cell
            return {"hash":sha256(cell).hexdigest(),"account":account,"lt":lt,
                    "utime":timestamp,"orig_status":orig,"raw":raw.hex()}
        first = make(10,100,"00"*32,0,"nonexist")
        second = make(20,150,first["hash"],10)
        self.assertEqual(account_predecessor("tonapi",first),(bytes(32),0))
        self.assertEqual(account_predecessor("tonapi",second),(bytes.fromhex(first["hash"]),10))
        self.assertEqual(account_chain_window("tonapi",[second,first],account=account,
            anchor_hash=second["hash"],anchor_lt=20,snapshot_utime=220,
            window_start=100,window_end=200),
            (bytes.fromhex(second["hash"]),bytes.fromhex(first["hash"])))
        for change in ({"hash":"22"*32},{"lt":21},{"utime":151},{"account":"0:"+"b"*64},
                       {"prev_trans_lt":11},{"prev_trans_hash":"22"*32},
                       {"raw":second["raw"][:-2]+"00"}):
            with self.assertRaises(ValueError):
                account_predecessor("tonapi",{**second,**change})

    async def test_exact_account_chain_fetch_requires_every_member_and_boundary(self):
        from unittest.mock import patch
        from app.integrations.ton_sdk_provider_pass import fetch_account_chain_window
        from app.scheduler.ton_provider_schedule import ProviderPassBudget
        wallet = "0:" + "a"*64
        h1, h2, h3 = ("11"*32, "22"*32, "33"*32)
        for provider in ("tonapi", "toncenter"):
            time_key = "utime" if provider == "tonapi" else "now"
            first = {"hash": h1, "lt": 30, time_key: 210, "account": wallet,
                     "prev_trans_hash": h2, "prev_trans_lt": 20}
            second = {"hash": h2, "lt": 20, time_key: 150, "account": wallet,
                      "prev_trans_hash": h3, "prev_trans_lt": 10}
            third = {"hash": h3, "lt": 10, time_key: 99, "account": wallet}
            def response(row):
                return row if provider == "tonapi" else {"transactions": [row]}
            args = dict(provider=provider, network="mainnet", account=wallet,
                        anchor_hash=h1, anchor_lt=30, snapshot_utime=220,
                        window_start=100, window_end=200, head_seqno=100,
                        budget=ProviderPassBudget.start(), max_transactions=3)
            reader = SimpleNamespace(exact_transaction=AsyncMock(
                side_effect=[response(x) for x in (first, second, third)]))
            with patch("app.integrations.ton_sdk_provider_pass._finality_for_transaction",
                       new_callable=AsyncMock, return_value=90) as finality:
                rows, membership = await fetch_account_chain_window(reader, **args)
                self.assertEqual(rows, (first, second, third))
                self.assertEqual(membership, {h1: 90, h2: 90, h3: 90})
                self.assertEqual(finality.await_count, 3)
            for bad_rows, cap in (((first, third), 3), ((first, second), 2)):
                reader.exact_transaction = AsyncMock(side_effect=[response(x) for x in bad_rows])
                with patch("app.integrations.ton_sdk_provider_pass._finality_for_transaction",
                           new_callable=AsyncMock, return_value=90):
                    with self.assertRaises(ValueError):
                        await fetch_account_chain_window(reader, **{**args, "max_transactions": cap})
            reader.exact_transaction = AsyncMock(return_value=response(first))
            with patch("app.integrations.ton_sdk_provider_pass._finality_for_transaction",
                       new_callable=AsyncMock, side_effect=ValueError("missing membership")):
                with self.assertRaises(ValueError):
                    await fetch_account_chain_window(reader, **args)
                self.assertEqual(reader.exact_transaction.await_count, 1)


    def test_native_index_must_match_entire_anchored_account_window(self):
        from app.integrations.ton_sdk_provider_pass import compare_native_account_window
        from app.integrations.ton_sdk_pagination import ProviderScan
        from base64 import b64encode
        account = "0:" + "a"*64
        h1, h2, h3, h4 = ("11"*32, "22"*32, "33"*32, "44"*32)
        for provider in ("tonapi", "toncenter"):
            time_key = "utime" if provider == "tonapi" else "now"
            def row(h, lt, time, prev, prev_lt):
                return {"hash": h, "lt": lt, time_key: time, "account": account,
                        "prev_trans_hash": prev, "prev_trans_lt": prev_lt}
            first = row(h1, 40, 210, h2, 30)
            inbound = row(h2, 30, 200, h3, 20)
            other = row(h3, 20, 100, h4, 10)
            boundary = row(h4, 10, 99, "00"*32, 0)
            chain = (first, inbound, other, boundary)
            encoded = {**inbound, "hash": b64encode(bytes.fromhex(h2)).decode()}
            complete = ProviderScan((encoded, other), True, "end_of_history")
            args = dict(provider=provider, account=account, anchor_hash=h1, anchor_lt=40,
                        snapshot_utime=220, window_start=100, window_end=200, head_seqno=100,
                        chain_rows=chain, membership={h: 90 for h in (h1,h2,h3,h4)},
                        scan=complete, resumed=False)
            self.assertEqual(compare_native_account_window(**args), (h2,h3))
            for change in (
                {"resumed": True},
                {"scan": ProviderScan((inbound,), True, "end_of_history")},
                {"scan": ProviderScan((inbound, other, other), True, "end_of_history")},
                {"scan": ProviderScan((inbound, other, boundary), True, "end_of_history")},
                {"scan": ProviderScan((inbound, {**other, "prev_trans_lt": 9}), True, "end_of_history")},
                {"scan": ProviderScan((inbound, other), False, "page_budget", 20)},
                {"membership": {h2:90,h3:90}},
                {"membership": {h1:90,h2:90,h3:90,h4:101}},
            ):
                with self.assertRaises(ValueError):
                    compare_native_account_window(**{**args, **change})
            empty = {**args, "window_start": 201, "window_end": 209,
                     "chain_rows": (first,inbound), "membership": {h1:90,h2:90},
                     "scan": ProviderScan((), True, "end_of_history")}
            self.assertEqual(compare_native_account_window(**empty), ())


    def test_jetton_index_matches_receiver_chain_without_discarding_other_rows(self):
        from unittest.mock import patch
        from app.integrations.ton_sdk_provider_pass import compare_jetton_account_window
        from app.integrations.ton_sdk_pagination import ProviderScan
        account, owner, master, sender, sw = ("0:"+x*64 for x in "abcde")
        h1,h2,h3,h4,send,msg = ("11"*32,"22"*32,"33"*32,"44"*32,"55"*32,"66"*32)
        for provider in ("tonapi","toncenter"):
            time_key = "utime" if provider == "tonapi" else "now"
            op_key = "op_code" if provider == "tonapi" else "opcode"
            body = {"raw_body":"aa"} if provider == "tonapi" else {"message_content":{"body":"qg=="}}
            inbound = {**body, "hash":msg, "source":sw, "destination":account,
                       "bounced":False, op_key:"0x178d4519"}
            ok = ({"success":True,"aborted":False,"compute_phase":{"success":True,"skipped":False},
                   "action_phase":{"success":True}} if provider == "tonapi" else
                  {"description":{"aborted":False,"compute_ph":{"success":True,"skipped":False},
                                  "action":{"success":True}}})
            def row(h,lt,ts,prev,prev_lt):
                return {**ok,"account":account,"hash":h,"lt":lt,time_key:ts,
                        "prev_trans_hash":prev,"prev_trans_lt":prev_lt}
            chain = (row(h1,40,210,h2,30), {**row(h2,30,200,h3,20),"in_msg":inbound},
                     row(h3,20,100,h4,10), row(h4,10,99,"00"*32,0))
            raw = {"source":sender,"destination":owner,"amount":"100",
                   "transaction_hash":h2 if provider=="tonapi" else send}
            if provider=="tonapi":
                raw.update(jetton={"address":master},utime=200,lt=30)
            else:
                raw.update(jetton_master=master,transaction_now=200,transaction_lt=29)
            path = {"source_transaction":raw["transaction_hash"],"sender_tx":send,
                    "receiver_tx":h2,"notification_tx":None,"recipient_wallet":account,
                    "sender_wallet":sw,"internal_message":msg,"internal_transfer":inbound}
            payload = {"atomic":100}
            item = {"capability":"jetton","raw":raw,"block_membership":True,
                    "jetton_path":path,"path_finality":{send:90,h2:90},"jetton_payload":payload}
            args = dict(provider=provider,owner=owner,master=master,account=account,
                        anchor_hash=h1,anchor_lt=40,snapshot_utime=220,window_start=100,
                        window_end=200,head_seqno=100,chain_rows=chain,
                        membership={h:90 for h in (h1,h2,h3,h4)},
                        scan=ProviderScan((raw,),True,"end_of_history"),
                        observations=[item],resumed=False)
            with patch("app.integrations.ton_sdk_provider_pass.jetton_payload_evidence",
                       return_value=payload):
                self.assertEqual(compare_jetton_account_window(**args),
                                 {"matched_receivers":(h2,), "matched_senders":(), "unresolved_chain":(h3,)})
                for change in (
                    {"scan":ProviderScan((),True,"end_of_history"),"observations":[]},
                    {"scan":ProviderScan((raw,raw),True,"end_of_history"),"observations":[item,item]},
                    {"resumed":True},
                    {"observations":[{**item,"path_finality":{send:90,h2:89}}]},
                    {"observations":[{**item,"jetton_path":{**path,"receiver_tx":h3}}]},
                    {"observations":[{**item,"jetton_payload":{"atomic":101}}]},
                ):
                    with self.assertRaises(ValueError):
                        compare_jetton_account_window(**{**args,**change})

    async def test_tonapi_trace_hydrates_exact_outbound_or_fails_closed(self):
        from app.integrations.ton_sdk_provider_pass import hydrate_tonapi_jetton_trace
        address = "0:" + "a"*64
        tx = {"hash": "11"*32, "account": {"address": address}, "lt": 12,
              "utime": 100, "success": True, "aborted": False,
              "action_phase": {"success": True, "total_actions": 1}, "out_msgs": []}
        trace = {"transaction": tx, "children": []}
        message = {"hash": "22"*32, "raw_body": "example"}
        exact = {**tx, "out_msgs": [message]}
        reader = SimpleNamespace(exact_transaction=AsyncMock(return_value=exact))
        async def admitted(fn, *args):
            return await fn(*args)
        hydrated = await hydrate_tonapi_jetton_trace(admitted, reader, trace, wallets={address})
        self.assertEqual(hydrated["transaction"]["out_msgs"], [message])
        self.assertEqual(trace["transaction"]["out_msgs"], [])
        reader.exact_transaction.assert_awaited_once_with(tx["hash"])
        for conflicting in ({**exact, "lt": 13}, {**exact, "out_msgs": []}):
            reader.exact_transaction = AsyncMock(return_value=conflicting)
            with self.assertRaises(ValueError):
                await hydrate_tonapi_jetton_trace(admitted, reader, trace, wallets={address})

    async def test_center_boundary_restart_and_conflict(self):
        a = {"lt": 12, "now": 110, "hash": "a"}
        tie = {**a, "hash": "tie"}
        first = AsyncMock(side_effect=[{"transactions": [a]}, {"transactions": [a, tie]}])
        scan = await scan_toncenter(first, jetton=False, start_utime=100, end_utime=200,
                                    limit=1, max_pages=1)
        self.assertEqual(scan.records, (a, tie))
        self.assertEqual(scan.next_before_lt, 12)
        self.assertEqual(first.await_args_list[1].kwargs["start_lt"], 12)
        b = {"lt": 11, "now": 109, "hash": "b"}
        resume = AsyncMock(side_effect=[{"transactions": [b]}, {"transactions": [b]}, {"transactions": []}])
        tail = await scan_toncenter(resume, jetton=False, start_utime=100, end_utime=200,
                                    limit=1, max_pages=2, resume_before_lt=scan.next_before_lt)
        self.assertTrue(tail.exhausted)
        self.assertEqual(resume.await_args_list[0].kwargs["end_lt"], 11)
        self.assertEqual(tail.records, (b,))
        for boundary, reason in (([], "boundary_conflict"), ([a]*1000, "boundary_saturated")):
            fetch = AsyncMock(side_effect=[{"transactions": [a]}, {"transactions": boundary}])
            partial = await scan_toncenter(fetch, jetton=False, start_utime=100, end_utime=200,
                                           limit=1, max_pages=1)
            self.assertEqual(partial.reason, reason)
            self.assertIsNone(partial.next_before_lt)
            self.assertEqual(partial.records, (a,))

    async def test_inflight_response_survives_budget_and_blocks_next_request(self):
        for provider in ("tonapi", "toncenter"):
            with self.subTest(provider=provider):
                now = [779.0]
                async def fetch(*args, **kwargs):
                    now[0] = 841.0
                    return {"transactions": [{"lt": 12, "utime": 110,
                                              "now": 110, "hash": "a"}]}
                native = AsyncMock(side_effect=fetch)
                reader = SimpleNamespace(
                    masterchain_head=AsyncMock(return_value={}),
                    jetton_wallet=AsyncMock(return_value={}),
                    native_page=native, jetton_page=AsyncMock(),
                    trace_by_transaction=AsyncMock(),
                )
                result = await run_provider_pass(
                    reader, provider=provider, network="mainnet", wallet="0:" + "a"*64,
                    masters={"EFHC": "0:" + "b"*64, "USDT": "0:" + "c"*64},
                    progress={"native": ProviderProgress(100, 200),
                              "jetton": ProviderProgress(100, 200)},
                    limit=1, max_pages=3, budget=ProviderPassBudget(0, lambda: now[0]),
                )
                self.assertTrue(result.admission_closed)
                self.assertFalse(result.complete_scan)
                self.assertEqual(result.scans["native"].reason, "admission_cutoff")
                self.assertEqual(len(result.scans["native"].records), 1)
                self.assertEqual(result.observations[0]["reason"], "admission_cutoff")
                self.assertIsNone(result.scans["native"].next_before_lt)
                native.assert_awaited_once()
                reader.jetton_page.assert_not_awaited()
                reader.trace_by_transaction.assert_not_awaited()
                payload = result.diagnostic_payload(slot=1800, network="mainnet",
                                                    wallet="0:" + "a"*64)
                self.assertFalse(payload["coverage_proven"])
                self.assertFalse(payload["settlement_allowed"])


class TonJettonEvidenceOffline(unittest.TestCase):
    def test_wallet_binding_is_exact(self):
        from app.integrations.ton_sdk_evidence import jetton_wallet_observation
        owner, master, wallet = ("0:" + x*64 for x in "abc")
        tonapi = {"jetton": {"address": master}, "wallet_address": {"address": wallet}}
        center = {"jetton_wallets": [{"owner": owner, "jetton": master, "address": wallet}]}
        self.assertEqual(jetton_wallet_observation("tonapi", tonapi, owner=owner, master=master), wallet)
        self.assertEqual(jetton_wallet_observation("toncenter", center, owner=owner, master=master), wallet)
        with self.assertRaises(ValueError):
            jetton_wallet_observation("toncenter", center, owner=wallet, master=master)
        with self.assertRaises(ValueError):
            jetton_wallet_observation("tonapi", tonapi, owner=owner, master=wallet)

    def test_finality_requires_exact_block_membership(self):
        from app.integrations.ton_sdk_evidence import tonapi_block_membership, tonapi_masterchain_reference
        block = {"workchain_id": 0, "shard": "8000000000000000", "seqno": 12,
                 "global_id": -239, "root_hash": "12"*32, "file_hash": "34"*32,
                 "master_ref": "(-1,100,8000000000000000)"}
        tx = {"hash": "56"*32, "lt": 500, "utime": 100, "account": {"address": "0:"+"a"*64},
              "block": "(0,8000000000000000,12)"}
        members = {"transactions": [tx]}
        self.assertEqual(tonapi_masterchain_reference(block, network="mainnet"), 100)
        self.assertTrue(tonapi_block_membership(tx, block, members, {"blocks": [block]}, network="mainnet"))
        self.assertFalse(tonapi_block_membership(tx, block, members, {"blocks": []}, network="mainnet"))
        with self.assertRaises(ValueError):
            tonapi_block_membership(tx, block, {"transactions": [{**tx, "utime": 101}]},
                                    {"blocks": [block]}, network="mainnet")
        with self.assertRaises(ValueError):
            tonapi_block_membership(tx, block, {"transactions": []}, {"blocks": [block]}, network="mainnet")
        with self.assertRaises(ValueError):
            tonapi_block_membership(tx, block, members, {"blocks": [{**block, "root_hash": "78"*32}]}, network="mainnet")

    def test_native_history_trace_binding_and_jetton_forward_value(self):
        from app.integrations.ton_sdk_evidence import native_observation, native_trace_evidence
        sender, owner = ("0:" + x*64 for x in "ab")
        for provider in ("tonapi", "toncenter"):
            msg = {"hash": "11"*32, "source": sender, "destination": owner,
                   "value": "10", "bounced": False}
            if provider == "tonapi":
                msg.update(msg_type="int_msg", op_code="0x00000000",
                           decoded_op_name="text_comment", decoded_body={"text": "MEMO"})
                row = {"success": True, "aborted": False, "utime": 100}
                op = "op_code"
            else:
                msg.update(opcode="0x00000000", message_content={
                    "decoded": {"type": "text_comment", "comment": "MEMO"}})
                row = {"description": {"aborted": False}, "now": 100}
                op = "opcode"
            row.update(hash="22"*32, lt=500, account=owner, in_msg=msg)
            obs = native_observation(provider, row, expected_account=owner)
            self.assertEqual(native_trace_evidence(provider, obs, row, expected_account=owner),
                             ("text_comment_candidate", "MEMO"))
            import base64
            alias = {**row, "hash": base64.b64encode(bytes.fromhex(row["hash"])).decode()}
            self.assertEqual(native_trace_evidence(provider, obs, alias, expected_account=owner),
                             ("text_comment_candidate", "MEMO"))
            forwarded = {**row, "in_msg": {**msg, op: "0x7362d09c"}}
            self.assertEqual(native_trace_evidence(provider, obs, forwarded, expected_account=owner),
                             ("jetton_protocol_value", None))
            for change in ({"value": "11"}, {"hash": "33"*32}, {"source": owner}):
                with self.assertRaises(ValueError):
                    native_trace_evidence(provider, obs, {**row, "in_msg": {**msg, **change}},
                                          expected_account=owner)
            unknown = {**row, "in_msg": {**msg, op: None}}
            self.assertEqual(native_trace_evidence(provider, obs, unknown, expected_account=owner),
                             ("unproven_comment_opcode", None))

    def test_center_exact_finality_and_network(self):
        from app.integrations.ton_sdk_evidence import toncenter_block_membership
        ref = {"workchain": 0, "shard": "8000000000000000", "seqno": 12}
        tx = {"hash": "56"*32, "lt": "500", "now": 100, "account": "0:"+"a"*64,
              "block_ref": ref, "finality": "finalized", "mc_block_seqno": 101}
        blocks = {"blocks": [{**ref, "global_id": -239, "root_hash": "12"*32, "file_hash": "34"*32}]}
        self.assertEqual(toncenter_block_membership(tx, {"transactions": [tx]}, blocks,
                         network="mainnet", head_seqno=101), 101)
        with self.assertRaises(ValueError):
            toncenter_block_membership(tx, {"transactions": [tx]}, blocks, network="testnet", head_seqno=101)
        with self.assertRaises(ValueError):
            toncenter_block_membership(tx, {"transactions": [tx]}, blocks, network="mainnet", head_seqno=100)

    def test_jetton_notification_edges_do_not_rekey(self):
        from app.integrations.ton_sdk_evidence import jetton_notification_link
        source, owner, master, sw, rw = ("0:"+x*64 for x in "abcde")
        internal = {"hash": "ab"*32, "source": sw, "destination": rw, "bounced": False,
                    "op_code": "0x178d4519"}
        notice = {"hash": "cd"*32, "source": rw, "destination": owner, "bounced": False,
                  "op_code": "0x7362d09c"}
        ok = {"success": True, "aborted": False, "compute_phase": {"success": True, "skipped": False},
              "action_phase": {"success": True}}
        send = {**ok, "hash": "11"*32, "account": sw, "out_msgs": [internal], "utime": 100, "lt": 10}
        recv = {**ok, "hash": "22"*32, "account": rw, "in_msg": internal, "out_msgs": [notice]}
        notify = {"hash": "33"*32, "account": owner, "in_msg": notice}
        trace = {"transaction": send, "children": [{"transaction": recv, "children": [{"transaction": notify}]}]}
        row = {"jetton": {"address": master}, "transaction_hash": send["hash"],
               "source": source, "destination": owner, "amount": "100", "utime": 100, "lt": 10}
        path = jetton_notification_link("tonapi", row, trace, recipient=owner,
                                       recipient_jetton_wallet=rw, sender_jetton_wallet=sw)
        self.assertEqual(path["source_transaction"], send["hash"])
        self.assertEqual(path["notification_tx"], notify["hash"])
        self.assertFalse(path["internal_body_agreement"])
        self.assertFalse(path["notification_body_agreement"])
        # Conflicting copies of one message are not evidence even if hashes match.
        internal["raw_body"] = "b5ee9c72"
        recv["in_msg"] = {**internal, "raw_body": "b5ee9c73"}
        with self.assertRaises(ValueError):
            jetton_notification_link("tonapi", row, trace, recipient=owner,
                                     recipient_jetton_wallet=rw, sender_jetton_wallet=sw)
        recv["in_msg"] = {**internal}
        notice["raw_body"] = "b5ee9c74"
        path = jetton_notification_link("tonapi", row, trace, recipient=owner,
                                        recipient_jetton_wallet=rw, sender_jetton_wallet=sw)
        self.assertTrue(path["internal_body_agreement"])
        self.assertTrue(path["notification_body_agreement"])
        # TonAPI receiver history can carry the linked internal message LT.
        internal["created_lt"] = 11
        recv["in_msg"] = {**internal}
        recv.update(lt=12, utime=100)
        history = {**row, "transaction_hash": recv["hash"], "lt": 11}
        linked = jetton_notification_link("tonapi", history, trace, recipient=owner,
                                          recipient_jetton_wallet=rw, sender_jetton_wallet=sw)
        self.assertEqual(linked["receiver_tx"], recv["hash"])
        for bad_lt in (9, 13):
            with self.assertRaises(ValueError):
                jetton_notification_link("tonapi", {**history, "lt": bad_lt}, trace,
                                         recipient=owner, recipient_jetton_wallet=rw, sender_jetton_wallet=sw)
        recv["in_msg"]["created_lt"] = 10
        with self.assertRaises(ValueError):
            jetton_notification_link("tonapi", history, trace, recipient=owner,
                                     recipient_jetton_wallet=rw, sender_jetton_wallet=sw)
        recv["in_msg"]["created_lt"] = 11
        # VarUInteger 16 and uint64 bounds, not a decimal conversion.
        from app.integrations.ton_sdk_evidence import jetton_observation
        for change in ({"amount": str(2**120)}, {"lt": 0}, {"lt": 2**64}):
            with self.assertRaises(ValueError):
                jetton_observation("tonapi", {**row, **change})
        with self.assertRaises(ValueError):
            jetton_notification_link("tonapi", row, trace, recipient=owner,
                                     recipient_jetton_wallet=sw, sender_jetton_wallet=rw)


    def test_jetton_tlb_amount_query_sender_and_memo(self):
        import base64
        from app.integrations.ton_jetton_body import decode_jetton_body, _crc32c
        from app.integrations.ton_sdk_evidence import jetton_payload_evidence
        self.assertEqual(_crc32c(b"123456789"), 0xe3069283)
        sender = "0:" + "a"*64
        def u(n, width):
            return f"{n:0{width}b}"
        def cell(bits, refs=b""):
            length = len(bits)
            if length % 8:
                bits += "1" + "0" * (7 - length % 8)
            data = int(bits, 2).to_bytes(len(bits)//8, "big") if bits else b""
            return bytes([len(refs), length//8 + (length+7)//8]) + data + refs
        def boc(parts, crc=False):
            body = b"".join(parts)
            raw = bytes.fromhex("b5ee9c72") + bytes([65 if crc else 1, 2, len(parts), 1, 0]) + len(body).to_bytes(2, "big") + b"\x00" + body
            return raw + _crc32c(raw).to_bytes(4, "little") if crc else raw
        def msg(op, amount=100, query=7, memo=b"EFHC", ref=False, forward=1):
            bits = u(op,32) + u(query,64) + u(1,4) + u(amount,8) + "100" + u(0,8) + u(int("a"*64,16),256)
            if op == 0x178d4519:
                bits += "00" + (u(1,4) + u(forward,8) if forward else u(0,4))
            tail = "" if memo is None else u(0,32) + "".join(u(x,8) for x in memo)
            return boc([cell(bits+"1", b"\x01"), cell(tail)], crc=True) if ref else boc([cell(bits+"0"+tail)])
        internal = msg(0x178d4519, ref=True)
        notice = msg(0x7362d09c)
        for provider in ("tonapi", "toncenter"):
            def wrap(raw):
                return {"raw_body": raw.hex()} if provider == "tonapi" else {"message_content": {"body": base64.b64encode(raw).decode()}}
            row = {"transaction_hash": "11"*32, "source": sender,
                   "destination": "0:"+"b"*64, "amount": "100"}
            master = "0:"+"c"*64
            if provider == "tonapi":
                row.update(jetton={"address": master}, utime=100, lt=10)
            else:
                row.update(jetton_master=master, transaction_now=100, transaction_lt=10,
                           query_id="7", forward_ton_amount="1")
            path = {"internal_body_agreement": True, "notification_body_agreement": True,
                    "notification_tx": "33"*32, "internal_transfer": wrap(internal), "notification": wrap(notice)}
            data = jetton_payload_evidence(provider, row, path)
            self.assertEqual((data["atomic"], data["query_id"], data["memo"]), (100, 7, "EFHC"))
            self.assertTrue(data["notified"])
            zero = msg(0x178d4519, memo=None, forward=0)
            silent_path = {**path, "notification": None, "notification_tx": None,
                           "notification_body_agreement": False, "internal_transfer": wrap(zero)}
            silent = jetton_payload_evidence(provider, {**row, "forward_ton_amount": "0"}, silent_path)
            self.assertEqual((silent["payload_kind"], silent["memo"], silent["notified"]), ("empty", None, False))
            with self.assertRaises(ValueError):
                jetton_payload_evidence(provider, row, {**silent_path, "internal_transfer": wrap(internal)})
            if provider == "tonapi":
                from app.integrations.ton_sdk_evidence import jetton_notification_link, historical_hash_candidates
                sw, rw, owner = ("0:" + x*64 for x in "deb")
                incoming = {**wrap(zero), "hash": "ab"*32, "source": sw, "destination": rw,
                            "bounced": False, "op_code": "0x178d4519"}
                ok = {"success": True, "aborted": False, "compute_phase": {"success": True, "skipped": False},
                      "action_phase": {"success": True}}
                send = {**ok, "hash": row["transaction_hash"], "account": sw, "out_msgs": [incoming], "utime": 100, "lt": 10}
                recv = {**ok, "hash": "22"*32, "account": rw, "in_msg": incoming, "out_msgs": []}
                trace = {"transaction": send, "children": [{"transaction": recv}]}
                linked = jetton_notification_link(provider, row, trace, recipient=owner,
                                                   recipient_jetton_wallet=rw, sender_jetton_wallet=sw)
                self.assertIsNone(linked["notification_tx"])
                self.assertIn(recv["hash"], historical_hash_candidates(row["transaction_hash"], linked))
            for conflict in (msg(0x7362d09c, amount=101), msg(0x7362d09c, query=8),
                             msg(0x7362d09c, memo=b"BAD"), msg(0x7362d09c, memo=b"\xff")):
                with self.assertRaises(ValueError):
                    jetton_payload_evidence(provider, row, {**path, "notification": wrap(conflict)})
            with self.assertRaises(ValueError):
                jetton_payload_evidence(provider, {**row, "amount": "101"}, path)
            with self.assertRaises(ValueError):
                decode_jetton_body(provider, wrap(internal[:-1] + bytes([internal[-1]^1])), opcode=0x178d4519)
            with self.assertRaises(ValueError):
                decode_jetton_body(provider, wrap(notice[:-1]), opcode=0x7362d09c)

    def test_historical_alias_lookup_never_grants_settlement(self):
        import base64
        from app.integrations.ton_sdk_evidence import historical_hash_candidates, historical_hash_diagnostic
        source = "12"*32
        receiver = "34"*32
        notice = "56"*32
        aliases = historical_hash_candidates(source, {"sender_tx": source, "receiver_tx": receiver,
                                                       "notification_tx": notice, "internal_message": "78"*32})
        encoded = base64.b64encode(bytes.fromhex(source)).decode()
        self.assertEqual(aliases[encoded], source)
        self.assertNotIn("78"*32, aliases)
        found = historical_hash_diagnostic(aliases, [("claim", encoded), ("inbox", encoded)])
        self.assertEqual(found["status"], "historical_key_found_requires_equivalence")
        self.assertFalse(found["settlement_allowed"])
        conflict = historical_hash_diagnostic(aliases, [("claim", encoded), ("inbox", notice)])
        self.assertEqual(conflict["status"], "ambiguous_historical_keys")
        self.assertFalse(conflict["settlement_allowed"])

    def test_jetton_owner_direction_never_infers_an_incoming_transfer(self):
        from app.integrations.ton_sdk_evidence import jetton_direction, jetton_observation
        owner, other, master, foreign = ("0:"+c*64 for c in "abcd")
        for provider in ("tonapi", "toncenter"):
            row = {"transaction_hash": "11"*32, "amount": 100,
                   "source": other, "destination": owner}
            if provider == "tonapi":
                row.update(jetton={"address": master}, lt=10, utime=100)
            else:
                row.update(jetton_master=master, transaction_lt=10, transaction_now=100)
            for source, dest, expected in (
                    (other, owner, "incoming"), (owner, other, "outgoing"),
                    (owner, owner, "self_transfer")):
                obs = jetton_observation(provider, {**row, "source": source, "destination": dest})
                self.assertEqual(jetton_direction(obs, owner=owner), expected)
            with self.assertRaises(ValueError):
                jetton_direction(jetton_observation(provider,
                    {**row, "source": foreign, "destination": other}), owner=owner)

    def test_progress_does_not_accept_boolean_schema_version(self):
        import json
        from app.scheduler.ton_provider_schedule import ProviderScope
        scope = ProviderScope("mainnet", "tonapi", "0:"+"a"*64, "native")
        raw = json.loads(ProviderProgress(100, 200).encode(scope))
        raw["version"] = True
        with self.assertRaises(ValueError):
            ProviderProgress.decode(scope, json.dumps(raw))


if __name__ == "__main__":
    unittest.main(verbosity=2)
