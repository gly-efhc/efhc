"""Read stored provider-pass facts only; no provider contact or payment data."""
import inspect
import json
from datetime import datetime, timezone
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_next as series
from . import release_series_install as install
from . import release_ton_health_diagnose as health

ERRORS={"ValueError","JettonWalletNotIndexed","TypeError","KeyError","TimeoutError",
        "ProviderCooldownActive","ProviderAdmissionUnavailable","RequestAdmissionClosed",
        "TONAPIError","TONAPIValidationError","TONAPIHTTPError","TONAPINotFoundError",
        "TONAPIHTTPStatusError","ToncenterError","ToncenterValidationError",
        "ToncenterAPIError","ToncenterHTTPError","ToncenterNotFoundError",
        "ClientResponseError","ClientError","HTTPStatusError","RuntimeError",
        "ServerTimeoutError","ClientConnectorError","other"}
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
             "recent_window_seconds","zero_blocks","zero_operation_count"}
PROGRESS_FIELDS={"window_seconds","has_cursor","has_coverage","revision"}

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
        f"jsonb_typeof(({wallet})->'wallet_address')='string' THEN 'scoped_wallet_present' "
        "ELSE 'scoped_wallet_missing' END ELSE 'other' END"
    )

def coverage_sql():
    fields={
        "executed_at":"executed_at","duration_sec":"duration_sec","status":"status",
        "coverage_proven":"CASE WHEN jsonb_typeof(doc->'coverage_proven')='boolean' THEN (doc->>'coverage_proven')::boolean END",
        "admission_closed":"CASE WHEN jsonb_typeof(doc->'admission_closed')='boolean' THEN (doc->>'admission_closed')::boolean END",
        "wallet_efhc_shape":wallet_shape("EFHC"),"wallet_usdt_shape":wallet_shape("USDT"),
        "wallet_efhc_error":enum_sql("doc#>>'{errors,wallet:EFHC}'",ERRORS),
        "wallet_usdt_error":enum_sql("doc#>>'{errors,wallet:USDT}'",ERRORS),
        "historical_zero_error":enum_sql("doc#>>'{errors,historical_zero:USDT}'",ERRORS),
        "account_state_error":enum_sql("doc#>>'{account_state_candidates,error,reason}'",ERRORS),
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
      AND payload IS NOT NULL
      AND executed_at >= TIMESTAMPTZ '2027-01-02T02:33:48+00:00'
   ORDER BY executed_at DESC LIMIT 3
 ) s
),
summaries AS (
 SELECT provider,json_agg({obj} ORDER BY executed_at DESC) AS rows
 FROM passes GROUP BY provider
),
latest AS (SELECT DISTINCT ON (provider) provider,doc FROM passes ORDER BY provider,executed_at DESC),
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
     'revision',{int_sql("state->>'revision'")}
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
            for key in ("coverage_proven","admission_closed"):
                if item[key] is not None and type(item[key]) is not bool:raise ValueError("flag")
            for key in ("wallet_efhc_error","wallet_usdt_error","historical_zero_error","account_state_error"):
                if item[key] is not None and item[key] not in ERRORS:raise ValueError("error class")
            for key in ("wallet_efhc_shape","wallet_usdt_shape"):
                if item[key] not in WALLET_SHAPES:raise ValueError("wallet shape")
            for key in ("native_reason","jetton_reason"):
                if item[key] is not None and item[key] not in REASONS:raise ValueError("scan reason")
            for key in ("native_transition","jetton_transition"):
                if item[key] is not None and item[key] not in TRANSITIONS:raise ValueError("transition")
            if item["recent_status"] is not None and item["recent_status"] not in TAIL_STATUSES|{"other"}:raise ValueError("tail")
            for key in ("duration_sec","native_count","jetton_count","recent_error_count","recent_native_count",
                        "recent_jetton_count","recent_window_seconds","zero_blocks","zero_operation_count"):
                if item[key] is not None and (type(item[key]) is not int or not 0<=item[key]<=10**12):raise ValueError("count")
        current=row["current_progress"]
        if not isinstance(current,dict) or set(current) not in (set(),{"native","jetton"}):raise ValueError("progress")
        for entry in current.values():
            if not isinstance(entry,dict) or set(entry)!=PROGRESS_FIELDS:raise ValueError("progress row")
            for key in ("window_seconds","revision"):
                if entry[key] is not None and (type(entry[key]) is not int or not 0<=entry[key]<=10**12):raise ValueError("progress integer")
            for key in ("has_cursor","has_coverage"):
                if entry[key] is not None and type(entry[key]) is not bool:raise ValueError("progress flag")
    return data

INSTALLED_CONFIRMED_AT=health.INSTALLED_CONFIRMED_AT
REMOTE=health.REMOTE+r'''
def diagnose_coverage():
    try:
        _,engine=validate_install()
        stable=prove_live(engine)
        out=subprocess.run(["/usr/bin/docker","exec",stable["db_container"],"sh","-ceu",
            'export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=8000"; exec psql -X -q -v ON_ERROR_STOP=1 -Atc "$1"',
            "efhc-read",COVERAGE_SQL],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            check=True,timeout=20,env=COMMAND_ENV,close_fds=True).stdout
        if not 0<len(out)<=16384 or prove_live(engine)!=stable:raise ValueError()
        return validate_coverage({"status":"READ_OK","observed_at":datetime.now(timezone.utc).isoformat(),
            "installed_confirmed_at":INSTALLED_CONFIRMED_AT,"providers":json.loads(out),
            "request_counts_measured":False,"exact_exception_text_stored":False})
    except Exception:
        return {"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}
'''
def remote_program():
    sets={k:globals()[k] for k in ("ERRORS","REASONS","WALLET_SHAPES","TAIL_STATUSES","TRANSITIONS","PASS_FIELDS","PROGRESS_FIELDS")}
    return (REMOTE+"\n"+"".join(k+"=set("+repr(sorted(v))+")\n" for k,v in sets.items())
        +"COVERAGE_SQL="+repr(coverage_sql())+"\n"+inspect.getsource(timestamp)+"\n"+inspect.getsource(validate_coverage)
        +"\nprint(json.dumps(diagnose_coverage(),separators=(\",\",\":\")))\n")
def start(control,raw):
    label="BRIDGE_RELEASE_TON_COVERAGE_DIAGNOSE"
    try:
        c,receipt=series.configured_candidate(raw)
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":False,"RECOVERY":False,
            "PRIOR_VERSION":series.PRIOR["version"],"PRIOR_SOURCE":series.PRIOR["source_sha"],
            "PRIOR_ARTIFACT":series.PRIOR["sfx_sha256"],
            "PRIOR_OPERATION":series.operation_id(series.PRIOR["source_sha"],series.PRIOR["sfx_sha256"]),
            "WORKER_SHA":install.NEW_WORKER_SHA,"TARGET_NUMBERED":True,"PREVIOUS":series.PRIOR,
            "INSTALLED_CONFIRMED_AT":INSTALLED_CONFIRMED_AT}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        result=json.loads(prior.transport_for(control).call(recovery.fixed_command(prefix+remote_program()),b"",120))
        recovery.publish(label,validate_coverage(result))
    except Exception:
        recovery.publish(label,{"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"})
