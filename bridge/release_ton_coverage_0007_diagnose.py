"""Read stored provider-pass facts only; no provider contact or payment data."""
import inspect
import json
import base64
import zlib
from datetime import datetime, timezone
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series
from . import release_ton_health_diagnose as health

ERRORS={"ValueError","JettonWalletNotIndexed","TypeError","KeyError","AttributeError","TimeoutError",
        "ProviderCooldownActive","ProviderAdmissionUnavailable","RequestAdmissionClosed",
        "TONAPIError","TONAPIValidationError","TONAPIHTTPError","TONAPINotFoundError",
        "TONAPIHTTPStatusError","ToncenterError","ToncenterValidationError",
        "ToncenterAPIError","ToncenterHTTPError","ToncenterNotFoundError",
        "ClientResponseError","ClientError","HTTPStatusError","RuntimeError",
        "ServerTimeoutError","ClientConnectorError","other"}
# Fixed signed HistoricalZeroEvidenceError.code allowlist; never raw upstream text.
ZERO_CODES={"block_invalid",
    "block_sequence_invalid",
    "block_transactions_budget",
    "block_transactions_incomplete",
    "getter_address_invalid",
    "getter_snapshot_conflict",
    "historical_block_order_conflict",
    "historical_lookup_budget",
    "lower_boundary_conflict",
    "master_transaction_invalid",
    "master_transaction_missing",
    "master_wallet_changed",
    "masterchain_boundaries_incomplete",
    "masterchain_boundaries_missing",
    "masterchain_candidate_invalid",
    "masterchain_interval_budget",
    "masterchain_lookup_conflict",
    "masterchain_sequence_conflict",
    "masterchain_snapshot_conflict",
    "owner_transfer_present",
    "shard_block_ambiguous",
    "shard_interval_conflict",
    "shard_predecessor_discontinuous",
    "shard_snapshot_missing",
    "shard_topology_conflict",
    "shard_unsupported",
    "transaction_identity_conflict",
    "upper_boundary_conflict",
    "wallet_address_unsupported",
    "wallet_ambiguous",
    "wallet_or_timestamp_conflict",
    "whole_window_required",
    "window_block_budget"}
# Fixed signed ValueError messages only; never output arbitrary provider text.
BINDING_ERRORS={"exotic or levelled cell in ordinary commitment","historical wallet state conflicts with pinned account leaf","historical Jetton wallet owner/master mismatch","historical Jetton wallet code mismatch","historical Jetton wallet StateInit address mismatch","missing historical TON Center wallet BoC","invalid TON Center wallet BoC encoding","unsupported historical wallet state init","unsupported historical account storage info","invalid historical account storage size","missing extra currency dictionary","unsupported TON provider","invalid pinned account block metadata","invalid pinned account snapshot scope","TonAPI state conflicts with absent account path","TonAPI account state address mismatch","invalid pinned ShardAccount last transaction","invalid pruned Account reference","pinned state path is pruned or exotic","TonAPI declared proof root mismatch","invalid TonAPI state proof encoding","unsupported BoC","invalid cell references","truncated TL-B","unsupported TL-B address","other"}
CANDIDATE_KINDS={"raw_proof_unverified","node_reported_state_unverified","other"}
ACCOUNT_STATES={"active","uninitialized","frozen","nonexist","other"}
REASONS={"admission_cutoff","invalid_row","empty_with_cursor","end_of_history",
         "invalid_cursor","nondecreasing_cursor","page_budget","boundary_saturated",
         "other"}
WALLET_SHAPES={"absent","indexed_empty","indexed_single","indexed_multiple",
               "scoped_wallet_present","scoped_wallet_missing","other"}
TAIL_STATUSES={"checked","partial","error"}
TRANSITIONS={"narrow_uncovered_window","accounted_cursor","replay_uncovered",
             "provider_attested_window_complete","other"}
PASS_FIELDS={"executed_at","duration_sec","status","coverage_proven","admission_closed",
             "wallet_efhc_error","wallet_usdt_error","wallet_efhc_shape","wallet_usdt_shape",
             "historical_zero_error","account_state_error","native_count","native_reason",
             "jetton_count","jetton_reason","native_transition","jetton_transition",
             "recent_status","recent_error_count","recent_native_count","recent_jetton_count",
             "recent_window_seconds","zero_blocks","zero_operation_count",
             "asset_proof","native_exhausted","jetton_exhausted","native_scan_error","jetton_scan_error","masterchain_error",
             "native_transition_covered","jetton_transition_covered",
             "snapshot_utime","native_scan_cursor","jetton_scan_cursor"}
ASSET_PROOF_FIELDS={"present","anchor_present","zero_proof_present","accounting_present",
                    "matched_count","unresolved_count","accounted_count","accounting_unresolved_count",
                    "accounted_matches","accounting_error","candidate_present","candidate_kind",
                    "candidate_authenticated","candidate_scope_match","binding_present","binding_error",
                    "binding_scope_match","binding_master_match","raw_state_present","node_state",
                    "node_last_positive","node_anchor_present","node_anchor_scope_match"}
PROGRESS_FIELDS={"window_seconds","has_cursor","has_coverage","revision","window_start","window_end","covered_until","last_completed_slot"}

def enum_sql(expr,allowed):
    names=",".join("'"+x+"'" for x in sorted(allowed))
    return f"CASE WHEN ({expr}) IN ({names}) THEN ({expr}) WHEN ({expr}) IS NOT NULL THEN 'other' END"

def int_sql(expr):
    return f"CASE WHEN ({expr}) ~ '^[0-9]{{1,12}}$' THEN ({expr})::bigint END"

def duration_sql(start,end):
    return f"CASE WHEN ({start}) ~ '^[0-9]{{1,12}}$' AND ({end}) ~ '^[0-9]{{1,12}}$' AND ({end})::bigint>=({start})::bigint THEN ({end})::bigint-({start})::bigint END"

def wallet_shape(asset):
    wallet=f"doc->'wallets'->'{asset}'"
    rows=f"({wallet})->'jetton_wallets'"
    return (
        f"CASE WHEN NOT COALESCE((doc->'wallets') ? '{asset}',false) THEN 'absent' "
        f"WHEN jsonb_typeof({rows})='array' THEN CASE jsonb_array_length({rows}) "
        "WHEN 0 THEN 'indexed_empty' WHEN 1 THEN 'indexed_single' ELSE 'indexed_multiple' END "
        f"WHEN jsonb_typeof(({wallet})->'jetton')='object' THEN CASE WHEN "
        f"(jsonb_typeof(({wallet})->'wallet_address')='string' OR "
        f"jsonb_typeof(({wallet})#>'{{wallet_address,address}}')='string') THEN 'scoped_wallet_present' "
        "ELSE 'scoped_wallet_missing' END ELSE 'other' END"
    )

def array_count(expr):
    return f"CASE WHEN jsonb_typeof({expr})='array' THEN jsonb_array_length({expr}) END"

def bool_sql(expr):
    return f"CASE WHEN jsonb_typeof({expr})='boolean' THEN ({expr})::boolean END"

def asset_proof_sql(asset):
    entry=f"(doc#>'{{provider_attested_windows,{asset}}}')"
    candidate=f"(doc#>'{{account_state_candidates,{asset}}}')"
    binding=f"({candidate}->'historical_wallet_binding')"
    node_anchor=f"({candidate}->'provider_attested_anchor')"
    selected_seq="COALESCE(doc#>>'{account_state_masterchain,last,seqno}',doc#>>'{account_state_masterchain,seqno}',doc#>>'{masterchain,last,seqno}',doc#>>'{masterchain,seqno}')"
    lookup=f"(doc->'wallets'->'{asset}')"
    master=f"COALESCE({lookup}#>>'{{jetton,address,address}}',{lookup}#>>'{{jetton,address}}',{lookup}#>>'{{jetton_wallets,0,jetton}}')"
    fields={
        "candidate_present":f"COALESCE(jsonb_typeof({candidate})='object',false)",
        "candidate_kind":enum_sql(f"{candidate}->>'kind'",CANDIDATE_KINDS),
        "candidate_authenticated":bool_sql(f"{candidate}->'authenticated'"),
        "candidate_scope_match":f"CASE WHEN jsonb_typeof({candidate})='object' THEN ({candidate}->>'provider')=doc->>'provider' AND ({candidate}->>'network')=doc->>'network' AND ({candidate}->>'masterchain_seqno')=({selected_seq}) END",
        "binding_present":f"COALESCE(jsonb_typeof({binding})='object',false)",
        "binding_error":enum_sql(f"{candidate}->>'historical_wallet_binding_error'",BINDING_ERRORS),
        "binding_scope_match":f"CASE WHEN jsonb_typeof({binding})='object' THEN ({binding}->>'account')=({candidate}->>'account') AND ({binding}->>'owner')=doc->>'wallet' END",
        "binding_master_match":f"CASE WHEN jsonb_typeof({binding})='object' AND ({master}) ~ '^-?[0-9]{{1,3}}:[0-9a-f]{{64}}$' THEN ({binding}->>'master')=({master}) END",
        "raw_state_present":f"CASE WHEN {candidate}->>'kind'='raw_proof_unverified' THEN COALESCE(jsonb_typeof({candidate}#>'{{response,state}}')='string' AND length({candidate}#>>'{{response,state}}')>0,false) END",
        "node_state":enum_sql(f"CASE WHEN {candidate}->>'kind'='node_reported_state_unverified' THEN {candidate}#>>'{{response,state}}' END",ACCOUNT_STATES),
        "node_last_positive":f"CASE WHEN {candidate}->>'kind'='node_reported_state_unverified' THEN COALESCE(({candidate}#>>'{{response,last_transaction_id,lt}}') ~ '^[1-9][0-9]{{0,19}}$',false) END",
        "node_anchor_present":f"COALESCE(jsonb_typeof({node_anchor})='object',false)",
        "node_anchor_scope_match":f"CASE WHEN jsonb_typeof({node_anchor})='object' THEN ({node_anchor}->>'account')=({candidate}->>'account') AND ({node_anchor}->>'provider')=doc->>'provider' AND ({node_anchor}->>'network')=doc->>'network' END",
        "present":f"COALESCE(jsonb_typeof({entry})='object',false)",
        "anchor_present":f"COALESCE({entry} ? 'provider_attested_anchor',false)",
        "zero_proof_present":f"COALESCE({entry} ? 'zero_operation_evidence',false)",
        "accounting_present":f"COALESCE(jsonb_typeof({entry}->'accounting')='object',false)",
        "matched_count":array_count(f"{entry}->'matched'"),
        "unresolved_count":array_count(f"{entry}->'unresolved'"),
        "accounted_count":array_count(f"{entry}#>'{{accounting,accounted}}'"),
        "accounting_unresolved_count":array_count(f"{entry}#>'{{accounting,unresolved}}'"),
        "accounted_matches":f"CASE WHEN jsonb_typeof({entry}->'matched')='array' AND jsonb_typeof({entry}#>'{{accounting,accounted}}')='array' THEN ({entry}->'matched')=({entry}#>'{{accounting,accounted}}') END",
        "accounting_error":enum_sql(f"{entry}->>'accounting_error'",ERRORS),
    }
    return "json_build_object("+",".join("'"+key+"',"+value for key,value in fields.items())+")"

def coverage_sql():
    fields={
        "executed_at":"executed_at","duration_sec":"duration_sec","status":"status",
        "coverage_proven":"CASE WHEN jsonb_typeof(doc->'coverage_proven')='boolean' THEN (doc->>'coverage_proven')::boolean END",
        "admission_closed":"CASE WHEN jsonb_typeof(doc->'admission_closed')='boolean' THEN (doc->>'admission_closed')::boolean END",
        "snapshot_utime":int_sql("COALESCE(doc#>>'{account_state_masterchain,last,gen_utime}',doc#>>'{account_state_masterchain,gen_utime}',doc#>>'{masterchain,last,gen_utime}',doc#>>'{masterchain,gen_utime}')"),
        "native_scan_cursor":"COALESCE(jsonb_typeof(doc#>'{scans,native,next_before_lt}')='number',false)",
        "jetton_scan_cursor":"COALESCE(jsonb_typeof(doc#>'{scans,jetton,next_before_lt}')='number',false)",
        "wallet_efhc_shape":wallet_shape("EFHC"),"wallet_usdt_shape":wallet_shape("USDT"),
        "wallet_efhc_error":enum_sql("doc#>>'{errors,wallet:EFHC}'",ERRORS),
        "wallet_usdt_error":enum_sql("doc#>>'{errors,wallet:USDT}'",ERRORS),
        "historical_zero_error":enum_sql("doc#>>'{errors,historical_zero:USDT}'",ERRORS|ZERO_CODES),
        "account_state_error":enum_sql("doc#>>'{account_state_candidates,error,reason}'",ERRORS),
        "masterchain_error":enum_sql("doc#>>'{errors,masterchain}'",ERRORS),
        "native_scan_error":enum_sql("doc#>>'{errors,native}'",ERRORS),
        "jetton_scan_error":enum_sql("doc#>>'{errors,jetton}'",ERRORS),
        "native_exhausted":bool_sql("doc#>'{scans,native,exhausted}'"),
        "jetton_exhausted":bool_sql("doc#>'{scans,jetton,exhausted}'"),
        "native_transition_covered":bool_sql("doc#>'{progress_transitions,native,coverage_proven}'"),
        "jetton_transition_covered":bool_sql("doc#>'{progress_transitions,jetton,coverage_proven}'"),
        "asset_proof":"json_build_object("+",".join("'"+asset+"',"+asset_proof_sql(asset) for asset in ("native","EFHC","USDT"))+")",
        "native_count":int_sql("doc#>>'{scans,native,count}'"),
        "native_reason":enum_sql("doc#>>'{scans,native,reason}'",REASONS),
        "jetton_count":int_sql("doc#>>'{scans,jetton,count}'"),
        "jetton_reason":enum_sql("doc#>>'{scans,jetton,reason}'",REASONS),
        "native_transition":enum_sql("doc#>>'{progress_transitions,native,kind}'",TRANSITIONS),
        "jetton_transition":enum_sql("doc#>>'{progress_transitions,jetton,kind}'",TRANSITIONS),
        "recent_status":enum_sql("doc#>>'{recent_tail,status}'",TAIL_STATUSES),
        "recent_error_count":int_sql("doc#>>'{recent_tail,error_count}'"),
        "recent_native_count":int_sql("doc#>>'{recent_tail,scans,native,count}'"),
        "recent_jetton_count":int_sql("doc#>>'{recent_tail,scans,jetton,count}'"),
        "recent_window_seconds":duration_sql("doc#>>'{recent_tail,window_start}'","doc#>>'{recent_tail,window_end}'"),
        "zero_blocks":"CASE WHEN jsonb_typeof(doc#>'{zero_operation_windows,USDT,blocks}')='array' THEN jsonb_array_length(doc#>'{zero_operation_windows,USDT,blocks}') END",
        "zero_operation_count":int_sql("doc#>>'{zero_operation_windows,USDT,operation_count}'"),
    }
    obj="json_build_object("+",".join("'"+key+"',"+val for key,val in fields.items())+")"
    current=duration_sql("state->>'window_start'","state->>'window_end'")
    return f"""
BEGIN TRANSACTION READ ONLY;
WITH providers(provider) AS (VALUES ('tonapi'),('toncenter')),
passes AS (
 SELECT p.provider,s.status,s.executed_at,s.duration_sec,s.payload::jsonb AS doc
 FROM providers p CROSS JOIN LATERAL (
   SELECT status,executed_at,duration_sec,payload
   FROM efhc_core.scheduler_task_log
   WHERE task_name='ton_sdk_candidate_'||p.provider
      AND status IN ('observed','partial')
      AND global_id IS NULL
      AND payload->>'kind'='sdk_runtime_pass'
      AND payload->>'network'='mainnet'
      AND payload IS NOT NULL
      AND executed_at >= TIMESTAMPTZ '2027-01-02T13:58:19+00:00'
   ORDER BY executed_at DESC,id DESC LIMIT 3
 ) s
),
summaries AS (
 SELECT provider,json_agg({obj} ORDER BY executed_at DESC) AS rows
 FROM passes GROUP BY provider
),
latest AS (
 SELECT p.provider,s.payload::jsonb AS doc
 FROM providers p CROSS JOIN LATERAL (
   SELECT payload FROM efhc_core.scheduler_task_log
   WHERE task_name='ton_sdk_candidate_'||p.provider
      AND global_id IS NULL AND status IN ('observed','partial')
      AND payload->>'kind'='sdk_runtime_pass' AND payload->>'network'='mainnet'
      AND executed_at IS NOT NULL ORDER BY executed_at DESC,id DESC LIMIT 1
 ) s
),
progress AS (
 SELECT l.provider,c.cap,s.value::jsonb AS state
 FROM latest l CROSS JOIN (VALUES ('native'),('jetton')) c(cap)
 LEFT JOIN efhc_core.app_settings s ON s.key =
  'scheduler.ton.progress.mainnet.'||l.provider||'.'||c.cap||'.'||
  encode(sha256(convert_to(l.doc->>'wallet','UTF8')),'hex')
 WHERE l.doc->>'wallet' ~ '^-?[0-9]{{1,3}}:[0-9a-f]{{64}}$'
),
progress_summary AS (
 SELECT provider,json_object_agg(cap,json_build_object(
     'window_seconds',{current},
     'has_cursor',CASE WHEN state IS NULL THEN NULL ELSE jsonb_typeof(state->'before_lt')='number' END,
     'has_coverage',CASE WHEN state IS NULL THEN NULL ELSE jsonb_typeof(state->'covered_until')='number' END,
     'revision',{int_sql("state->>'revision'")},
     'window_start',{int_sql("state->>'window_start'")},
     'window_end',{int_sql("state->>'window_end'")},
     'covered_until',{int_sql("state->>'covered_until'")},
     'last_completed_slot',{int_sql("state->>'last_completed_slot'")}
 )) AS current_progress FROM progress GROUP BY provider
)
SELECT json_object_agg(p.provider,json_build_object(
 'passes',COALESCE(s.rows,'[]'::json),
 'current_progress',COALESCE(q.current_progress,'{{}}'::json)
))
FROM providers p LEFT JOIN summaries s ON s.provider=p.provider
LEFT JOIN progress_summary q ON q.provider=p.provider;
ROLLBACK;
"""

def timestamp(value):
    if not isinstance(value,str) or not 10<=len(value)<=40 or datetime.fromisoformat(value).utcoffset() is None:
        raise ValueError("timestamp")

def validate_coverage(data):
    if data=={"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}:return data
    if (not isinstance(data,dict) or set(data)!={"status","observed_at","installed_confirmed_at","providers","request_counts_measured","exact_exception_text_stored"}
            or data["status"]!="READ_OK" or data["installed_confirmed_at"]!=INSTALLED_CONFIRMED_AT
            or data["request_counts_measured"] is not False or data["exact_exception_text_stored"] is not False):
        raise ValueError("response")
    timestamp(data["observed_at"])
    if not isinstance(data["providers"],dict) or set(data["providers"])!={"tonapi","toncenter"}:raise ValueError("providers")
    cutoff=datetime.fromisoformat(INSTALLED_CONFIRMED_AT)
    for row in data["providers"].values():
        if not isinstance(row,dict) or set(row)!={"passes","current_progress"}:raise ValueError("row")
        if not isinstance(row["passes"],list) or len(row["passes"])>3:raise ValueError("passes")
        for item in row["passes"]:
            if not isinstance(item,dict) or set(item)!=PASS_FIELDS or item["status"] not in {"observed","partial"}:
                raise ValueError("pass")
            timestamp(item["executed_at"])
            if datetime.fromisoformat(item["executed_at"])<cutoff:raise ValueError("old pass")
            for key in ("coverage_proven","admission_closed","native_exhausted","jetton_exhausted","native_transition_covered","jetton_transition_covered","native_scan_cursor","jetton_scan_cursor"):
                if item[key] is not None and type(item[key]) is not bool:raise ValueError("flag")
            for key in ("wallet_efhc_error","wallet_usdt_error","account_state_error","native_scan_error","jetton_scan_error","masterchain_error"):
                if item[key] is not None and item[key] not in ERRORS:raise ValueError("error class")
            if item["historical_zero_error"] is not None and item["historical_zero_error"] not in ERRORS|ZERO_CODES:raise ValueError("error class")
            for key in ("wallet_efhc_shape","wallet_usdt_shape"):
                if item[key] not in WALLET_SHAPES:raise ValueError("wallet shape")
            for key in ("native_reason","jetton_reason"):
                if item[key] is not None and item[key] not in REASONS:raise ValueError("scan reason")
            for key in ("native_transition","jetton_transition"):
                if item[key] is not None and item[key] not in TRANSITIONS:raise ValueError("transition")
            if item["recent_status"] is not None and item["recent_status"] not in TAIL_STATUSES|{"other"}:raise ValueError("tail")
            proof=item["asset_proof"]
            if not isinstance(proof,dict) or set(proof)!={"native","EFHC","USDT"}:raise ValueError("asset proof")
            for entry in proof.values():
                if not isinstance(entry,dict) or set(entry)!=ASSET_PROOF_FIELDS:raise ValueError("asset shape")
                for key in ("present","anchor_present","zero_proof_present","accounting_present","candidate_present","binding_present","node_anchor_present"):
                    if type(entry[key]) is not bool:raise ValueError("asset flag")
                for key in ("matched_count","unresolved_count","accounted_count","accounting_unresolved_count"):
                    if entry[key] is not None and (type(entry[key]) is not int or not 0<=entry[key]<=10**12):raise ValueError("asset count")
                if entry["accounted_matches"] is not None and type(entry["accounted_matches"]) is not bool:raise ValueError("asset accounting")
                if entry["accounting_error"] is not None and entry["accounting_error"] not in ERRORS:raise ValueError("asset error")
                for key in ("candidate_authenticated","candidate_scope_match","binding_scope_match","binding_master_match","raw_state_present","node_last_positive","node_anchor_scope_match"):
                    if entry[key] is not None and type(entry[key]) is not bool:raise ValueError("asset flag")
                for key,allowed in (("candidate_kind",CANDIDATE_KINDS),("binding_error",BINDING_ERRORS),("node_state",ACCOUNT_STATES)):
                    if entry[key] is not None and entry[key] not in allowed:raise ValueError("asset error")

            for key in ("duration_sec","native_count","jetton_count","recent_error_count","recent_native_count",
                        "recent_jetton_count","recent_window_seconds","zero_blocks","zero_operation_count","snapshot_utime"):
                if item[key] is not None and (type(item[key]) is not int or not 0<=item[key]<=10**12):raise ValueError("count")
        current=row["current_progress"]
        if not isinstance(current,dict) or set(current) not in (set(),{"native","jetton"}):raise ValueError("progress")
        for entry in current.values():
            if not isinstance(entry,dict) or set(entry)!=PROGRESS_FIELDS:raise ValueError("progress row")
            for key in ("window_seconds","revision","window_start","window_end","covered_until","last_completed_slot"):
                if entry[key] is not None and (type(entry[key]) is not int or not 0<=entry[key]<=10**12):raise ValueError("progress integer")
            for key in ("has_cursor","has_coverage"):
                if entry[key] is not None and type(entry[key]) is not bool:raise ValueError("progress flag")
    return data

INSTALLED_CONFIRMED_AT="2027-01-02T13:58:19+00:00"
REMOTE=health.REMOTE

QUEUE_KINDS={"shop_submission","deposit_submission","payout_verification","provider_recent",
             "provider_history","provider_reconcile","inbox_retry","http_request"}
QUEUE_PROVIDERS={"tonapi","toncenter","unassigned"}
HTTP_OUTCOMES={"admitted","completed","failed","unknown_after_admission","cancelled","expired"}
HTTP_CLASSES={"1xx","2xx","3xx","4xx","429","5xx"}
CREDENTIAL_STATES={"working","not_configured","unchecked","access_error","rate_limit",
                   "timeout","network_error","invalid_response","unavailable"}
QUEUE_SQL=r"""
BEGIN TRANSACTION READ ONLY;
WITH q AS (
 SELECT COALESCE(required_provider,leased_provider,preferred_provider,'unassigned') AS provider,
 kind,count(*) FILTER(WHERE state='pending') AS pending,
 count(*) FILTER(WHERE state='pending' AND due_at<=now()) AS due_now,
 count(*) FILTER(WHERE state='leased') AS leased,
 count(*) FILTER(WHERE state='leased' AND lease_until<=now()) AS expired_lease,
 count(*) FILTER(WHERE state='done') AS done,
 min(due_at) FILTER(WHERE state='pending') AS next_due,max(updated_at) AS last_activity,
 max(finished_at) AS last_done,max(attempt_count) AS max_attempts
 FROM efhc_core.ton_verification_jobs GROUP BY 1,2
), http AS (
 SELECT required_provider AS provider,technical_outcome,
 CASE WHEN http_status=429 THEN '429'
 WHEN http_status BETWEEN 100 AND 599 THEN (http_status/100)::text||'xx' END AS response_class,
 count(*) AS n,max(finished_at) AS last_response,min(http_interval_ms) AS min_interval_ms
 FROM efhc_core.ton_verification_jobs WHERE kind='http_request'
 AND created_at>=TIMESTAMPTZ '2027-01-02T13:58:19+00:00' GROUP BY 1,2,3
), latest AS (
 SELECT DISTINCT ON(task_name) task_name,status,executed_at,
 (payload->>'coverage_proven')='true' AS coverage_proven,
 MAX(executed_at) FILTER(WHERE status='observed' AND payload->>'coverage_proven'='true')
 OVER(PARTITION BY task_name) AS last_verified_at
 FROM efhc_core.scheduler_task_log WHERE task_name IN('ton_sdk_candidate_tonapi','ton_sdk_candidate_toncenter')
 AND global_id IS NULL AND status IN('observed','partial') AND executed_at IS NOT NULL
 AND payload->>'kind'='sdk_runtime_pass' AND payload->>'network'='mainnet'
 ORDER BY task_name,executed_at DESC,id DESC
), credential AS (
 SELECT p.provider,h.value::jsonb->>'status' AS status,h.value::jsonb->>'checked_at' AS checked_at,
 h.updated_at AS updated_at FROM (VALUES('tonapi'),('toncenter'))p(provider)
 LEFT JOIN efhc_core.app_settings h ON h.key='ton.credentials.health.'||p.provider
), discovery AS (
 SELECT value::jsonb AS doc,updated_at FROM efhc_core.app_settings
 WHERE key='scheduler.ton.daily_discovery'
)
SELECT json_build_object('observed_at',now(),
 'queue',COALESCE((SELECT json_agg(q ORDER BY provider,kind) FROM q),'[]'::json),
 'http',COALESCE((SELECT json_agg(http ORDER BY provider,technical_outcome,response_class) FROM http),'[]'::json),
 'latest_ui',COALESCE((SELECT json_agg(latest ORDER BY task_name) FROM latest),'[]'::json),
 'credentials',COALESCE((SELECT json_agg(credential ORDER BY provider) FROM credential),'[]'::json),
 'positive_discovery',(SELECT json_build_object(
  'target',CASE WHEN doc->>'target' ~ '^[0-9]{1,12}$' THEN (doc->>'target')::bigint END,
  'start',CASE WHEN doc->>'start' ~ '^[0-9]{1,12}$' THEN (doc->>'start')::bigint END,
  'end',CASE WHEN doc->>'end' ~ '^[0-9]{1,12}$' THEN (doc->>'end')::bigint END,
  'updated_at',updated_at) FROM discovery));
ROLLBACK;
"""

def count(value):
    if type(value) is not int or not 0<=value<=10**12:
        raise ValueError("aggregate count")

def nullable_stamp(value):
    if value is not None:
        timestamp(value)

def validate_queue(data):
    if not isinstance(data,dict) or set(data)!={"observed_at","queue","http","latest_ui","credentials","positive_discovery"}:
        raise ValueError("queue response")
    timestamp(data["observed_at"])
    for field,bound in (("queue",24),("http",100),("latest_ui",2),("credentials",2)):
        if not isinstance(data[field],list) or len(data[field])>bound:
            raise ValueError("row bound")
    seen=set()
    for row in data["queue"]:
        if not isinstance(row,dict) or set(row)!={"provider","kind","pending","due_now","leased","expired_lease","done","next_due","last_activity","last_done","max_attempts"}:
            raise ValueError("queue row")
        if row["provider"] not in QUEUE_PROVIDERS or row["kind"] not in QUEUE_KINDS:
            raise ValueError("queue enum")
        identity=(row["provider"],row["kind"])
        if identity in seen:raise ValueError("duplicate queue row")
        seen.add(identity)
        for key in ("pending","due_now","leased","expired_lease","done","max_attempts"):
            count(row[key])
        if row["due_now"]>row["pending"] or row["expired_lease"]>row["leased"]:
            raise ValueError("queue counts")
        for key in ("next_due","last_activity","last_done"):
            nullable_stamp(row[key])
    seen=set()
    for row in data["http"]:
        if not isinstance(row,dict) or set(row)!={"provider","technical_outcome","response_class","n","last_response","min_interval_ms"}:
            raise ValueError("HTTP row")
        if (row["provider"] not in {"tonapi","toncenter"}
                or row["technical_outcome"] not in HTTP_OUTCOMES|{None}
                or row["response_class"] not in HTTP_CLASSES|{None}):
            raise ValueError("HTTP enum")
        identity=(row["provider"],row["technical_outcome"],row["response_class"])
        if identity in seen:raise ValueError("duplicate HTTP row")
        seen.add(identity)
        if row["min_interval_ms"] is not None:
            count(row["min_interval_ms"])
            if row["min_interval_ms"]<2000:raise ValueError("HTTP interval")
        count(row["n"])
        nullable_stamp(row["last_response"])
    seen=set()
    for row in data["latest_ui"]:
        if not isinstance(row,dict) or set(row)!={"task_name","status","executed_at","coverage_proven","last_verified_at"}:
            raise ValueError("UI row")
        if row["task_name"] not in {"ton_sdk_candidate_tonapi","ton_sdk_candidate_toncenter"} or row["status"] not in {"observed","partial"}:
            raise ValueError("UI enum")
        if row["task_name"] in seen:raise ValueError("duplicate UI row")
        seen.add(row["task_name"])
        if row["coverage_proven"] is not None and type(row["coverage_proven"]) is not bool:
            raise ValueError("UI coverage")
        timestamp(row["executed_at"]);nullable_stamp(row["last_verified_at"])
    seen=set()
    for row in data["credentials"]:
        if not isinstance(row,dict) or set(row)!={"provider","status","checked_at","updated_at"}:
            raise ValueError("credential row")
        if row["provider"] not in {"tonapi","toncenter"} or row["status"] not in CREDENTIAL_STATES|{None}:
            raise ValueError("credential enum")
        if row["provider"] in seen:raise ValueError("duplicate credential row")
        seen.add(row["provider"])
        nullable_stamp(row["checked_at"]);nullable_stamp(row["updated_at"])
    if seen!={"tonapi","toncenter"}:raise ValueError("missing credentials")
    discovery=data["positive_discovery"]
    if discovery is not None:
        if not isinstance(discovery,dict) or set(discovery)!={"target","start","end","updated_at"}:
            raise ValueError("discovery shape")
        for key in ("target","start","end"):
            count(discovery[key])
        if not discovery["start"]<=discovery["end"]<=discovery["target"]:raise ValueError("discovery range")
        timestamp(discovery["updated_at"])
    return data

PHASES={"CONFIG","PROGRAM","TRANSPORT","REMOTE_JSON","LOCAL_VALIDATE","NATIVE_INSTALL",
        "LIVE_IDENTITY","COVERAGE_SQL","COVERAGE_JSON","COVERAGE_VALIDATE","QUEUE_SQL",
        "QUEUE_JSON","QUEUE_VALIDATE","LIVE_RECHECK","OUTPUT_BOUND"}
SAFE_ERRORS={"ValueError","KeyError","TypeError","AttributeError","FileNotFoundError","PermissionError",
             "OSError","RuntimeError","TimeoutError","TimeoutExpired","CalledProcessError",
             "JSONDecodeError","SyntaxError","NameError","OverflowError","BootstrapSSHError","other"}
REASON_CODES={
    "native worker pin":"WORKER_PIN","native config pin":"WORKER_CONFIG",
    "native marker":"WORKER_MARKER","native lock identity":"WORKER_LOCK",
    "native not successful":"JOURNAL_NOT_SUCCESS","numbered receipt":"NUMBERED_RECEIPT",
    "numbered active identity":"ACTIVE_LINK","numbered metadata":"ACTIVE_METADATA",
    "numbered retained package":"RETAINED_PACKAGE","stage identity":"STAGE_IDENTITY",
    "database identity":"DB_IDENTITY","project":"PROJECT_IDENTITY",
    "candidate envelope":"CANDIDATE_ENVELOPE","candidate pins":"CANDIDATE_PINS",
    "response":"COVERAGE_RESPONSE","providers":"COVERAGE_PROVIDERS","row":"COVERAGE_ROW",
    "passes":"COVERAGE_PASSES","pass":"COVERAGE_PASS","old pass":"COVERAGE_CUTOFF",
    "flag":"COVERAGE_FLAG","error class":"COVERAGE_ERROR_ENUM","wallet shape":"WALLET_SHAPE",
    "scan reason":"SCAN_REASON","transition":"TRANSITION","tail":"RECENT_TAIL",
    "asset proof":"ASSET_PROOF","asset shape":"ASSET_SHAPE","asset flag":"ASSET_FLAG",
    "asset count":"ASSET_COUNT","asset accounting":"ASSET_ACCOUNTING","asset error":"ASSET_ERROR",
    "count":"COVERAGE_COUNT","progress":"PROGRESS","progress row":"PROGRESS_ROW",
    "progress integer":"PROGRESS_INTEGER","progress flag":"PROGRESS_FLAG","timestamp":"TIMESTAMP",
    "queue response":"QUEUE_RESPONSE","row bound":"QUEUE_ROW_BOUND","queue row":"QUEUE_ROW",
    "queue enum":"QUEUE_ENUM","duplicate queue row":"QUEUE_DUPLICATE","queue counts":"QUEUE_COUNTS",
    "aggregate count":"AGGREGATE_COUNT","HTTP row":"HTTP_ROW","HTTP enum":"HTTP_ENUM",
    "duplicate HTTP row":"HTTP_DUPLICATE","HTTP interval":"HTTP_INTERVAL",
    "UI row":"UI_ROW","UI enum":"UI_ENUM","duplicate UI row":"UI_DUPLICATE","UI coverage":"UI_COVERAGE",
    "credential row":"CREDENTIAL_ROW","credential enum":"CREDENTIAL_ENUM",
    "duplicate credential row":"CREDENTIAL_DUPLICATE","missing credentials":"MISSING_CREDENTIALS",
    "read bound":"READ_BOUND","psql unavailable":"PSQL_UNAVAILABLE",
    "live identity changed":"IDENTITY_CHANGED","result":"RESULT_SHAPE",
    "coverage":"RESULT_COVERAGE","unproven numbered success":"NUMBERED_SUCCESS",
    "discovery shape":"DISCOVERY_SHAPE","discovery range":"DISCOVERY_RANGE",
    "receipt expired":"RECEIPT_EXPIRED","expired":"RECEIPT_EXPIRED",
    "output limit":"SSH_OUTPUT_LIMIT","timeout":"SSH_TIMEOUT","unavailable":"SSH_UNAVAILABLE",
    "host pin mismatch":"SSH_HOST_PIN","invalid pin":"SSH_INVALID_PIN","compressed bound":"WIRE_BOUND",
}

def failure(phase,exc,sqlstate=None):
    name=type(exc).__name__
    reason=REASON_CODES.get(str(exc),"OTHER") if type(exc) is ValueError else "OTHER"
    # SQLSTATE is extracted from psql's sqlstate-only stderr, never copied raw.
    return {"phase":phase,"exception":name if name in SAFE_ERRORS else "other",
            "reason":reason,"sqlstate":sqlstate}

def validate_failure(value):
    if not isinstance(value,dict) or set(value)!={"phase","exception","reason","sqlstate"}:
        raise ValueError("result")
    if value["phase"] not in PHASES or value["exception"] not in SAFE_ERRORS or value["reason"] not in set(REASON_CODES.values())|{"OTHER"}:
        raise ValueError("result")
    sqlstate=value["sqlstate"]
    if sqlstate is not None and (not isinstance(sqlstate,str) or len(sqlstate)!=5 or not sqlstate.isascii() or any(ch not in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" for ch in sqlstate)):
        raise ValueError("result")
    return value

def validate_result(data):
    if not isinstance(data,dict):raise ValueError("result")
    if data.get("status")=="BLOCKED":
        if set(data)!={"status","failure"}:raise ValueError("result")
        validate_failure(data["failure"])
        return data
    if set(data)!={"status","coverage","queue_evidence","http_retention_hours","failures"} or data["status"] not in {"READ_OK","READ_PARTIAL","READ_NO_EVIDENCE"} or data["http_retention_hours"]!=48:
        raise ValueError("result")
    failures=data["failures"]
    if not isinstance(failures,dict) or set(failures)-{"coverage","queue"}:
        raise ValueError("result")
    for item in failures.values():validate_failure(item)
    if data["coverage"] is not None:
        if "coverage" in failures or validate_coverage(data["coverage"])["status"]!="READ_OK":
            raise ValueError("coverage")
    elif "coverage" not in failures:raise ValueError("result")
    if data["queue_evidence"] is not None:
        if "queue" in failures:raise ValueError("result")
        validate_queue(data["queue_evidence"])
    elif "queue" not in failures:raise ValueError("result")
    if data["status"]!=("READ_NO_EVIDENCE" if len(failures)==2 else "READ_PARTIAL" if failures else "READ_OK"):
        raise ValueError("result")
    return data


def encode_wire(value):
    validate_result(value)
    raw=json.dumps(value,separators=(",",":"),ensure_ascii=True).encode("ascii")
    if len(raw)>65536:raise ValueError("compressed bound")
    encoded=base64.b64encode(zlib.compress(raw,9)).decode("ascii")
    if len(encoded)>3900:raise ValueError("compressed bound")
    return {"encoding":"zlib+base64","data":encoded}

def decode_wire(raw):
    if not 0<len(raw)<=4096:raise ValueError("compressed bound")
    value=json.loads(raw)
    if not isinstance(value,dict) or set(value)!={"encoding","data"} or value["encoding"]!="zlib+base64":
        raise ValueError("result")
    compressed=value["data"]
    if not isinstance(compressed,str) or not 0<len(compressed)<=3900:
        raise ValueError("compressed bound")
    stream=zlib.decompressobj()
    plain=stream.decompress(base64.b64decode(compressed,validate=True),65537)
    if len(plain)>65536 or not stream.eof or stream.unconsumed_tail or stream.unused_data:
        raise ValueError("compressed bound")
    return validate_result(json.loads(plain))

def wire_result(value):
    try:
        return encode_wire(value)
    except Exception as exc:
        return encode_wire({"status":"BLOCKED","failure":failure("OUTPUT_BOUND",exc)})


REMOTE += r'''
def sql_read(stable,query,phase):
    try:
        result=subprocess.run(["/usr/bin/docker","exec",stable["db_container"],"sh","-ceu",
            'export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=8000"; exec psql -X -q -v ON_ERROR_STOP=1 -v VERBOSITY=sqlstate -Atc "$1"',
            "efhc-read",query],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            check=False,timeout=20,env=COMMAND_ENV,close_fds=True)
        if result.returncode!=0:
            # Exact SQLSTATE only; never expose stderr text.
            hits=re.findall(rb"(?m)^ERROR:\\s+([A-Z0-9]{5})\\s*$",result.stderr[:8192])
            state=hits[-1].decode("ascii") if hits else None
            return None,failure(phase,ValueError("psql unavailable"),state)
        if not 0<len(result.stdout)<=24576:
            raise ValueError("read bound")
        return result.stdout,None
    except Exception as exc:
        return None,failure(phase,exc)

def diagnose_combined():
    phase="NATIVE_INSTALL"
    try:
        _,engine=validate_install()
        phase="LIVE_IDENTITY"
        stable=prove_live(engine)
        coverage=queue_data=None
        failures={}
        out,err=sql_read(stable,COVERAGE_SQL,"COVERAGE_SQL")
        if err is not None:
            failures["coverage"]=err
        else:
            phase="COVERAGE_JSON"
            try:
                records=json.loads(out)
                phase="COVERAGE_VALIDATE"
                coverage=validate_coverage({"status":"READ_OK","observed_at":datetime.now(timezone.utc).isoformat(),
                    "installed_confirmed_at":INSTALLED_CONFIRMED_AT,"providers":records,
                    "request_counts_measured":False,"exact_exception_text_stored":False})
            except Exception as exc:
                failures["coverage"]=failure(phase,exc)
        out,err=sql_read(stable,QUEUE_SQL,"QUEUE_SQL")
        if err is not None:
            failures["queue"]=err
        else:
            phase="QUEUE_JSON"
            try:
                records=json.loads(out)
                phase="QUEUE_VALIDATE"
                queue_data=validate_queue(records)
            except Exception as exc:
                failures["queue"]=failure(phase,exc)
        phase="LIVE_RECHECK"
        if prove_live(engine)!=stable:raise ValueError("live identity changed")
        return validate_result({"status":"READ_NO_EVIDENCE" if len(failures)==2 else "READ_PARTIAL" if failures else "READ_OK",
            "coverage":coverage,"queue_evidence":queue_data,"http_retention_hours":48,
            "failures":failures})
    except Exception as exc:
        return {"status":"BLOCKED","failure":failure(phase,exc)}
'''
def remote_program():
    sets={k:globals()[k] for k in ("ERRORS","ZERO_CODES","BINDING_ERRORS","CANDIDATE_KINDS","ACCOUNT_STATES","REASONS","WALLET_SHAPES","TAIL_STATUSES","TRANSITIONS","PASS_FIELDS","PROGRESS_FIELDS","ASSET_PROOF_FIELDS","QUEUE_KINDS","QUEUE_PROVIDERS","HTTP_OUTCOMES","HTTP_CLASSES","CREDENTIAL_STATES","PHASES","SAFE_ERRORS")}
    return (REMOTE+"\n"+"".join(k+"=set("+repr(sorted(v))+")\n" for k,v in sets.items())
        +"import base64,zlib\nREASON_CODES="+repr(REASON_CODES)+"\n"+"COVERAGE_SQL="+repr(coverage_sql())+"\n"+inspect.getsource(timestamp)+"\n"+inspect.getsource(validate_coverage)
        +"\nQUEUE_SQL="+repr(QUEUE_SQL)+"\n"+"\n".join(inspect.getsource(fn) for fn in (count,nullable_stamp,validate_queue,failure,validate_failure,validate_result,encode_wire,wire_result))
        +"\nprint(json.dumps(wire_result(diagnose_combined()),separators=(\",\",\":\")))\n")
def start(control,raw):
    label="BRIDGE_RELEASE_TON_COVERAGE_0007_DIAGNOSE"
    phase="CONFIG"
    try:
        c,receipt=series.configured_candidate(raw)
        phase="PROGRAM"
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":False,"RECOVERY":False,
            "PRIOR_VERSION":series.PRIOR_IDENTITY,"PRIOR_SOURCE":series.PRIOR["source_sha"],
            "PRIOR_ARTIFACT":series.PRIOR["sfx_sha256"],
            "PRIOR_OPERATION":series.operation_id(series.PRIOR["source_sha"],series.PRIOR["sfx_sha256"]),
            "WORKER_SHA":series.EXPECTED_WORKER,"TARGET_NUMBERED":True,"PREVIOUS":series.PRIOR,
            "INSTALLED_CONFIRMED_AT":INSTALLED_CONFIRMED_AT}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        command=recovery.fixed_command(prefix+remote_program())
        phase="TRANSPORT"
        raw_result=prior.transport_for(control).call(command,b"",120)
        phase="REMOTE_JSON"
        result=decode_wire(raw_result)
        phase="LOCAL_VALIDATE"
        recovery.publish(label,validate_result(result))
    except Exception as exc:
        recovery.publish(label,{"status":"BLOCKED","failure":failure(phase,exc)})
