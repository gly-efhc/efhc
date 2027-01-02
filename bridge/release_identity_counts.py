"""Read-only RELEASE verified identity provider aggregates; no user records."""
import json
import threading
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series
from . import release_adsgram_csp_0007 as csp
from . import release_adsgram_guard_0007 as guard

PROBE=r'''
import json
from app.release.database_connection import connect
def read():
    with connect() as conn:
        conn.set_session(readonly=True,autocommit=False)
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='8s'")
            cur.execute("""WITH a AS (
              SELECT global_id,bool_or(provider='ton') AS has_ton,
                bool_or(provider='telegram') AS has_telegram,
                bool_or(provider IN ('google','apple','facebook','discord','github')) AS has_social,
                count(DISTINCT provider) AS n
              FROM efhc_core.user_identities WHERE status='active' AND is_verified IS TRUE GROUP BY global_id
            ), p AS (
              SELECT CASE WHEN provider IN ('ton','telegram','google','apple','facebook','discord','github')
                THEN provider ELSE 'other' END AS provider,
                count(*) AS identity_rows,count(DISTINCT global_id) AS owners
              FROM efhc_core.user_identities WHERE status='active' AND is_verified IS TRUE GROUP BY 1
            ) SELECT current_timestamp AS measured_at,(SELECT count(*) FROM efhc_core.users) AS user_rows,
              count(*) AS verified_owners,count(*) FILTER (WHERE has_ton) AS ton_owners,
              count(*) FILTER (WHERE has_ton AND n=1) AS ton_only,
              count(*) FILTER (WHERE has_ton AND (has_telegram OR has_social)) AS ton_with_alternate,
              count(*) FILTER (WHERE has_telegram) AS telegram_owners,
              count(*) FILTER (WHERE has_social) AS social_owners,
              (SELECT json_agg(p ORDER BY provider) FROM p) AS provider_summary FROM a""")
            row=cur.fetchone()
        conn.rollback()
    providers=[]
    for item in row[8] or []:
        if item.get("provider") not in {"ton","telegram","google","apple","facebook","discord","github","other"}:raise ValueError("provider category")
        providers.append({"provider":item["provider"],"identity_rows":int(item["identity_rows"]),"owners":int(item["owners"])})
    return dict(zip(("measured_at","user_rows","verified_owners","ton_owners","ton_only","ton_with_alternate","telegram_owners","social_owners"),
        [row[0].isoformat(),*map(int,row[1:8])]),provider_summary=providers)
try:print("EFHC_IDENTITY_COUNTS "+json.dumps(read(),separators=(",",":")))
except Exception as exc:
    state=getattr(exc,"pgcode",None)
    print("EFHC_IDENTITY_COUNTS "+json.dumps({"blocked":True,
      "error_class":type(exc).__name__ if type(exc).__name__ in {"OperationalError","ProgrammingError","UndefinedColumn","UndefinedTable","QueryCanceled","InsufficientPrivilege","ValueError"} else "OTHER",
      "sqlstate":state if state in {"42703","42P01","57014","42501","08006","28P01"} else None},separators=(",",":")))
'''
REMOTE=r'''
def observe():
    active,env,project=layout();services,volume=containers(project)
    backend=services["backend"]
    rp=root/("adsgram-guard-"+C["series"]+"-"+GUARD_PUBLIC_HEAD[:12]+".json")
    safe(rp);record=read_metadata(rp)
    if (record.get("status")!="SUCCESS" or record.get("source")!=C["source_sha"]
        or record.get("public_head")!=GUARD_PUBLIC_HEAD or record.get("pages_sha")!=GUARD_PAGES_SHA
        or record.get("candidate_backend")!="sha256:9d1f6955989bde3950c5e07f92ffe97ceb7c1433b28194f0a2af745eef769132"
        or record.get("candidate_backend")!=backend["image"] or image_id("efhc-backend:"+C["source_sha"])!=backend["image"]
        or record.get("db_volume_preserved") is not True or record.get("environment_preserved") is not True
        or record.get("signed_source_preserved") is not True):
        raise ValueError("exact RELEASE backend")
    probe=docker("exec",backend["id"],"python","-B","-c",PROBE_CODE,seconds=35,maxbytes=4096,allow_fail=True)
    if probe.returncode:raise ValueError("backend probe")
    marker=b"EFHC_IDENTITY_COUNTS "
    rows=[line[len(marker):] for line in probe.stdout.splitlines() if line.startswith(marker)]
    if len(rows)!=1:raise ValueError("probe marker")
    result=json.loads(rows[0])
    if result.get("blocked") is True:return dict(result,status="READ_BLOCKED")
    return dict(result,status="READ_OK",source=C["source_sha"],identity=IDENTITY)
'''
def start(control,raw):
    try:
        c,_=series.configured_candidate(raw)
        pins={"C":c,"IDENTITY":series.TARGET_IDENTITY,"PUBLIC_SHA":csp.PUBLIC_SHA,
            "SOURCE_BLOBS":csp.SOURCE_BLOBS,"BEFORE_SHA":csp.BEFORE_SHA,"AFTER_SHA":csp.AFTER_SHA,
            "EXPECTED_WORKER":series.EXPECTED_WORKER,"APPROVED_OLD_IMAGE":csp.APPROVED_OLD_IMAGE,
            "CSP_BEFORE":csp.CSP_BEFORE,"CSP_AFTER":csp.CSP_AFTER,"GUARD_PUBLIC_HEAD":guard.PUBLIC_HEAD,
            "GUARD_PAGES_SHA":guard.PAGES_SHA,"PROBE_CODE":PROBE}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        def watch():
            try:
                script=prefix+recovery.recovery_paths(prior.COMMON)+csp.REMOTE+REMOTE+"\nprint(json.dumps(observe(),separators=(\",\",\":\")))\n"
                value=json.loads(prior.transport_for(control).call(recovery.fixed_command(script),b"",120))
                if value.get("status") not in {"READ_OK","READ_BLOCKED"}:raise ValueError("status")
                recovery.publish("BRIDGE_RELEASE_IDENTITY_COUNTS",value)
            except Exception as exc:
                recovery.publish("BRIDGE_RELEASE_IDENTITY_COUNTS",{"status":"READ_BLOCKED","error_class":type(exc).__name__ if type(exc).__name__ in {"ValueError","OSError","TimeoutExpired","JSONDecodeError"} else "OTHER"})
        threading.Thread(target=watch,daemon=True).start()
    except Exception:print("BRIDGE_RELEASE_IDENTITY_COUNTS_BLOCKED",flush=True)
