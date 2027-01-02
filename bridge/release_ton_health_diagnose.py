"""Exact installed-release TON credential health, read-only and redacted."""
import hashlib
import json
from datetime import datetime, timezone
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as update
from . import release_update_post_diagnose as post
from . import release_series_next as series
from . import release_series_install as install

INSTALLED_CONFIRMED_AT="2027-01-02T02:33:48+00:00"

REMOTE=update.COMMON+post.NATIVE+r'''
from datetime import datetime, timezone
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
# Numbered RELEASE persists actual shared cooldown evidence; no request
# counter exists. Null means no measured field, never zero or false.
NUMBERED_SQL=SQL.replace(
    "'failed_slot_updated_at',sl.updated_at,",
    "'failed_slot_updated_at',sl.updated_at,"
    "'cooldown_observed_ms',NULLIF((a.value::jsonb->>'cooldown_observed_ms')::bigint,0),"
    "'cooldown_until_ms',NULLIF((a.value::jsonb->>'cooldown_until_ms')::bigint,0),"
).replace(
    "'coverage_proven',COALESCE(",
    "'admission_closed',CASE WHEN jsonb_typeof(s.payload::jsonb->'admission_closed')='boolean' "
    "THEN (s.payload::jsonb->>'admission_closed')::boolean ELSE NULL END,"
    "'coverage_proven',COALESCE("
).replace(
    "LEFT JOIN efhc_core.ton_provider_credentials c",
    "LEFT JOIN efhc_core.app_settings a ON a.key='ton.request.admission.'||p.provider\n"
    "LEFT JOIN efhc_core.ton_provider_credentials c"
)
def numbered():
    return globals().get("TARGET_NUMBERED",False) is True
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
    if numbered():
        identity=C["version"]+"."+C["series"]
        if row.get("observed_release_id")!=identity:
            raise ValueError("numbered receipt")
        link=release/"current"
        if not link.is_symlink() or link.resolve(strict=True)!=release/"releases"/identity:
            raise ValueError("numbered active identity")
        actual=link.resolve(strict=True)
        meta=json.loads((actual/"RELEASE_METADATA.json").read_bytes())
        previous={"version":PREVIOUS["version"],"series":PREVIOUS["series"],
            "source_commit":PREVIOUS["source_sha"],"zip_sha256":PREVIOUS["inner_zip_sha256"],
            "manifest_sha256":PREVIOUS["manifest_sha256"],"signer_fingerprint":FINGERPRINT}
        if (meta!={"version":C["version"],"series":C["series"],"source_commit":C["source_sha"],
            "legacy_predecessor":previous} or (actual/"VERSION").read_text().strip()!=C["version"]):
            raise ValueError("numbered metadata")
        package=release/"packages"/("EFHC_Bot_v"+identity.replace(".","_")+".zip")
        checksum=package.with_suffix(package.suffix+".sha256");safe(package);safe(checksum)
        if (digest(package)!=C["inner_zip_sha256"] or
            checksum.read_bytes()!=(C["inner_zip_sha256"]+"  "+package.name+"\n").encode()):
            raise ValueError("numbered retained package")
    else:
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
        "efhc-read",NUMBERED_SQL if numbered() else SQL],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        check=True,timeout=20,env=COMMAND_ENV,close_fds=True).stdout
    if not 0<len(out)<=8192:raise ValueError("database response")
    return validate_status(json.loads(out),numbered())
def diagnose():
    try:
        _,engine=validate_install()
        stable=prove_live(engine)
        providers=read_status(stable)
        if prove_live(engine)!=stable:raise ValueError("database identity")
        result={"status":"READ_OK","providers":providers}
        if numbered():
            result.update(installed_confirmed_at=INSTALLED_CONFIRMED_AT,
                observed_at=datetime.now(timezone.utc).isoformat(),request_counts_measured=False)
        return result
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

def validate_status(data,numbered=False):
    if not isinstance(data,dict) or set(data)!={"tonapi","toncenter"}:
        raise ValueError("providers")
    for row in data.values():
        if (not isinstance(row,dict) or set(row)!=PROVIDER_KEYS | ({"cooldown_observed_ms","cooldown_until_ms"} if numbered else set())
            or (row["status"] is not None and row["status"] not in STATUSES)
            or type(row["override_present"]) is not bool
            or row["override_present"]!=(row["override_updated_at"] is not None)
            or (row["failed_slot"] is not None and
                (type(row["failed_slot"]) is not int or not 0<=row["failed_slot"]<2**63))
            or not isinstance(row["recent_passes"],list) or len(row["recent_passes"])>3):
            raise ValueError("provider shape")
        for field in ("checked_at","health_updated_at","override_updated_at","failed_slot_updated_at"):
            validate_timestamp(row[field])
        if numbered:
            observed=row["cooldown_observed_ms"];until=row["cooldown_until_ms"]
            for value in (observed,until):
                if value is not None and (type(value) is not int or not 0<value<2**63):
                    raise ValueError("cooldown timestamp")
            if (observed is None)!=(until is None) or (observed is not None and until<observed):
                raise ValueError("cooldown ordering")
        for entry in row["recent_passes"]:
            if (not isinstance(entry,dict) or set(entry)!=PASS_KEYS | ({"admission_closed"} if numbered else set())
                or entry["status"] not in {"observed","partial","warning"}
                or entry["executed_at"] is None
                or (entry["duration_sec"] is not None and
                    (type(entry["duration_sec"]) is not int or not 0<=entry["duration_sec"]<2**31))
                or (entry["slot"] is not None and
                    (not isinstance(entry["slot"],str) or not entry["slot"].isascii()
                     or not entry["slot"].isdecimal() or len(entry["slot"])>19))
                or any(type(entry[flag]) is not bool for flag in PASS_FLAGS)
                or (numbered and entry["admission_closed"] is not None and type(entry["admission_closed"]) is not bool)):
                raise ValueError("pass shape")
            validate_timestamp(entry["executed_at"])
    return data

def validate(data):
    if isinstance(data,dict) and data=={"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}:
        return data
    if not isinstance(data,dict) or set(data)!={"status","providers"} or data["status"]!="READ_OK":
        raise ValueError("response")
    return {"status":"READ_OK","providers":validate_status(data["providers"])}

def validate_numbered(data):
    if data=={"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}:
        return data
    if (not isinstance(data,dict) or set(data)!={"status","providers",
        "installed_confirmed_at","observed_at","request_counts_measured"}
        or data["status"]!="READ_OK" or data["installed_confirmed_at"]!=INSTALLED_CONFIRMED_AT
        or data["request_counts_measured"] is not False):
        raise ValueError("numbered response")
    validate_timestamp(data["observed_at"])
    cutoff=datetime.fromisoformat(INSTALLED_CONFIRMED_AT)
    if datetime.fromisoformat(data["observed_at"])<cutoff:
        raise ValueError("readback predates installation")
    providers=validate_status(data["providers"],True)
    for row in providers.values():
        checked=row["checked_at"]
        row["checked_after_install"]=None if checked is None else datetime.fromisoformat(checked)>=cutoff
        value=row["cooldown_observed_ms"]
        row["cooldown_after_install"]=None if value is None else value>=int(cutoff.timestamp()*1000)
        for entry in row["recent_passes"]:
            entry["executed_after_install"]=datetime.fromisoformat(entry["executed_at"])>=cutoff
    return data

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
        incoming=json.loads(raw)
        numbered=incoming.get("expected",{}).get("series")=="0006"
        if numbered:
            c,receipt=series.configured_candidate(raw)
            pins={"C":c,"RECEIPT":receipt,"ADDITIVE":False,"RECOVERY":False,
                "PRIOR_VERSION":series.PRIOR["version"],"PRIOR_SOURCE":series.PRIOR["source_sha"],
                "PRIOR_ARTIFACT":series.PRIOR["sfx_sha256"],
                "PRIOR_OPERATION":series.operation_id(series.PRIOR["source_sha"],series.PRIOR["sfx_sha256"]),
                "WORKER_SHA":install.NEW_WORKER_SHA,"TARGET_NUMBERED":True,
                "PREVIOUS":series.PRIOR,"INSTALLED_CONFIRMED_AT":INSTALLED_CONFIRMED_AT}
        else:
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
        recovery.publish(label,(validate_numbered if numbered else validate)(json.loads(raw_result)))
    except Exception:
        recovery.publish(label,{"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"})
