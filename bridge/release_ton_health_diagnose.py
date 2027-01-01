"""Exact installed-release TON credential health, read-only and redacted."""
import hashlib
import json
from datetime import datetime
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as update
from . import release_update_post_diagnose as post

REMOTE=update.COMMON+post.NATIVE+r'''
from datetime import datetime
SQL="""
BEGIN TRANSACTION READ ONLY;
WITH providers(provider) AS (VALUES ('tonapi'), ('toncenter'))
SELECT json_object_agg(p.provider,json_build_object(
    'status',h.value::jsonb->>'status',
    'checked_at',h.value::jsonb->>'checked_at',
    'health_updated_at',h.updated_at,
    'override_present',c.provider IS NOT NULL,
    'override_updated_at',c.updated_at,
    'failed_slot',sl.value::bigint,
    'failed_slot_updated_at',sl.updated_at,
    'recent_passes',COALESCE((
        SELECT json_agg(json_build_object(
            'status',s.status,'executed_at',s.executed_at,
            'duration_sec',s.duration_sec,
            'slot',s.payload::jsonb->>'slot',
            'has_head',COALESCE(
                jsonb_typeof(s.payload::jsonb->'masterchain')='object',false),
            'masterchain_error',COALESCE(
                (s.payload::jsonb->'errors') ? 'masterchain',false),
            'wallet_error',COALESCE(
                (s.payload::jsonb->'errors') ?| ARRAY['wallet:EFHC','wallet:USDT'],false),
            'scan_error',COALESCE(
                (s.payload::jsonb->'errors') ?| ARRAY['native','jetton'],false),
            'coverage_proven',COALESCE(
                s.payload::jsonb->>'coverage_proven'='true',false)
        ) ORDER BY s.executed_at DESC)
        FROM (
            SELECT status,executed_at,duration_sec,payload
            FROM efhc_core.scheduler_task_log
            WHERE task_name='ton_sdk_candidate_'||p.provider
              AND status IN ('observed','partial','warning')
              AND executed_at IS NOT NULL
            ORDER BY executed_at DESC LIMIT 3
        ) s
    ),'[]'::json)
))
FROM providers p
LEFT JOIN efhc_core.app_settings h
  ON h.key='ton.credentials.health.'||p.provider
LEFT JOIN efhc_core.app_settings sl
  ON sl.key='ton.credentials.health.slot.'||p.provider
LEFT JOIN efhc_core.ton_provider_credentials c
  ON c.provider=p.provider;
ROLLBACK;
"""
def db_identity():
    project_file=release/"shared/compose-project"
    safe(project_file)
    project=project_file.read_text("ascii").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}",project):
        raise ValueError("project")
    def docker(args):
        raw=subprocess.run(["/usr/bin/docker",*args],stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,
            timeout=20,env=COMMAND_ENV,close_fds=True).stdout
        if len(raw)>256:raise ValueError("database identity")
        lines=raw.decode("ascii").splitlines()
        if len(lines)!=1 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",lines[0]):
            raise ValueError("database identity")
        return lines[0]
    volume=docker(["volume","ls","--quiet","--filter",
        "label=com.docker.compose.project="+project,"--filter",
        "label=com.docker.compose.volume=efhc_postgres_data"])
    db=docker(["ps","--filter","label=com.docker.compose.project="+project,
        "--filter","label=com.docker.compose.service=db","--format","{{.ID}}"])
    return {"project":project,"db_volume":volume,"db_container":db}
def prove_live(engine):
    j=engine._read_journal()
    row=j["operations"][NEW_OP]
    if not (j["active"] is None and row["request"]==NEW_REQUEST
        and row.get("status")=="SUCCEEDED"
        and row.get("observed_version")==C["version"]
        and row.get("observed_release_sha")==C["source_sha"]
        and row.get("health_ok") is True):
        raise ValueError("native not successful")
    active_is(C["version"],C["source_sha"])
    report=read_metadata(stage_marker)
    if not (report.get("operation_id")==NEW_OP
        and report.get("artifact_sha256")==C["sfx_sha256"]
        and report.get("source_sha")==C["source_sha"]
        and report.get("compatible") is True):
        raise ValueError("stage identity")
    stable=db_identity()
    if any(report[k]!=stable[k] for k in stable):
        raise ValueError("database identity")
    return stable
def read_status(stable):
    out=subprocess.run(["/usr/bin/docker","exec",stable["db_container"],"sh","-ceu",
        'export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=8000"; exec psql -X -q -v ON_ERROR_STOP=1 -Atc "$1"',
        "efhc-read",SQL],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        check=True,timeout=20,env=COMMAND_ENV,close_fds=True).stdout
    if not 0<len(out)<=8192:raise ValueError("database response")
    return validate_status(json.loads(out))
def diagnose():
    try:
        _,engine=validate_install()
        stable=prove_live(engine)
        providers=read_status(stable)
        if prove_live(engine)!=stable:raise ValueError("database identity")
        return {"status":"READ_OK","providers":providers}
    except Exception:
        return {"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}
'''
STATUSES={"working","not_configured","unchecked","access_error","rate_limit",
    "timeout","network_error","invalid_response","unavailable"}
PROVIDER_KEYS={"status","checked_at","health_updated_at","override_present",
    "override_updated_at","failed_slot","failed_slot_updated_at","recent_passes"}
PASS_KEYS={"status","executed_at","duration_sec","slot","has_head",
    "masterchain_error","wallet_error","scan_error","coverage_proven"}
PASS_FLAGS={"has_head","masterchain_error","wallet_error","scan_error","coverage_proven"}

def validate_timestamp(value):
    if value is not None:
        if not isinstance(value,str) or not 10<=len(value)<=40:
            raise ValueError("timestamp")
        if datetime.fromisoformat(value).utcoffset() is None:
            raise ValueError("timezone")

def validate_status(data):
    if not isinstance(data,dict) or set(data)!={"tonapi","toncenter"}:
        raise ValueError("providers")
    for row in data.values():
        if (not isinstance(row,dict) or set(row)!=PROVIDER_KEYS
            or (row["status"] is not None and row["status"] not in STATUSES)
            or type(row["override_present"]) is not bool
            or row["override_present"]!=(row["override_updated_at"] is not None)
            or (row["failed_slot"] is not None and
                (type(row["failed_slot"]) is not int or not 0<=row["failed_slot"]<2**63))
            or not isinstance(row["recent_passes"],list) or len(row["recent_passes"])>3):
            raise ValueError("provider shape")
        for field in ("checked_at","health_updated_at","override_updated_at","failed_slot_updated_at"):
            validate_timestamp(row[field])
        for entry in row["recent_passes"]:
            if (not isinstance(entry,dict) or set(entry)!=PASS_KEYS
                or entry["status"] not in {"observed","partial","warning"}
                or entry["executed_at"] is None
                or (entry["duration_sec"] is not None and
                    (type(entry["duration_sec"]) is not int or not 0<=entry["duration_sec"]<2**31))
                or (entry["slot"] is not None and
                    (not isinstance(entry["slot"],str) or not entry["slot"].isascii()
                     or not entry["slot"].isdecimal() or len(entry["slot"])>19))
                or any(type(entry[flag]) is not bool for flag in PASS_FLAGS)):
                raise ValueError("pass shape")
            validate_timestamp(entry["executed_at"])
    return data

def validate(data):
    if isinstance(data,dict) and data=={"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}:
        return data
    if not isinstance(data,dict) or set(data)!={"status","providers"} or data["status"]!="READ_OK":
        raise ValueError("response")
    return {"status":"READ_OK","providers":validate_status(data["providers"])}

def remote_program():
    import inspect
    sets={"STATUSES":STATUSES,"PROVIDER_KEYS":PROVIDER_KEYS,
          "PASS_KEYS":PASS_KEYS,"PASS_FLAGS":PASS_FLAGS}
    return (REMOTE+"\n"+"".join(k+"=set("+repr(sorted(v))+")\n" for k,v in sets.items())
        +inspect.getsource(validate_timestamp)+"\n"+inspect.getsource(validate_status)
        +"\nprint(json.dumps(diagnose(),separators=(\",\",\":\")))\n")

def start(control,raw):
    label="BRIDGE_RELEASE_TON_HEALTH_DIAGNOSE"
    try:
        c,receipt=update.config(raw)
        if not update.is_recovery(c):raise ValueError("exact target")
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"RECOVERY":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION,
              "FAILED_OPERATION":update.FAILED_OPERATION,"FAILED_SOURCE":update.APPROVED_TARGET["source_sha"],
              "FAILED_ARTIFACT":update.APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":update.APPROVED_TARGET["series"],
              "WORKER_SHA":hashlib.sha256(recovery.worker_source().encode()).hexdigest()}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        raw_result=prior.transport_for(control).call(recovery.fixed_command(prefix+remote_program()),b"",120)
        recovery.publish(label,validate(json.loads(raw_result)))
    except Exception:
        recovery.publish(label,{"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"})
