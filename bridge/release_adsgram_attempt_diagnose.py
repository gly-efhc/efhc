"""Read-only AdsGram attempt proof on exact installed numbered release and CSP overlay."""
import base64
import json
import threading
import zlib
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series
from . import release_adsgram_csp_0007 as csp

PROBE = r'''
import json
CUT="2027-01-02T14:23:23Z"
ERRORS={"NO_FILL","NOT_CONFIGURED","DISABLED","NOT_SUPPORTED","GEO_NOT_SUPPORTED","LANG_NOT_SUPPORTED",
    "SDK_LOAD_FAILED","TIMEOUT","USER_SKIPPED","PROVIDER_ERROR","VERIFICATION_FAILED",
    "DAILY_LIMIT_REACHED","SESSION_EXPIRED","PROVIDER_SESSION_EXPIRED","PROVIDER_COOLDOWN",
    "PLAYBACK_TIMEOUT","PLAYBACK_FAILED","REWARD_NOT_ALLOWED"}
STATUS={"rewarded","no_fill","failed","skipped","expired","fraud_rejected",
    "created","provider_selected","loading","shown","completed","verified","pending_verification"}
EVENTS={"ad_requested","preload_started","preload_success","preload_failed","client_failure"}|{"session_created","provider_selected","provider_error","timeout","no_fill","shown","completed","verified","rewarded","client_complete","verification_failed","fraud_rejected","skipped","expired","reward_pending","ad_shown","client_completed","provider_verified","reward_granted"}
def category(v,allowed):
    return v if v in allowed else None if v is None else "OTHER"
def stamp(v):
    return v.isoformat() if v is not None else None
def block(v):
    v=str(v or "").strip()
    return {"present":bool(v),"expected":v=="69370","numeric":v.isascii() and v.isdecimal()}
def events(cur,sid):
    cur.execute("SELECT event_type,metadata_json->>'reason',ts FROM efhc_core.ad_events WHERE session_id=%s ORDER BY ts DESC,id DESC LIMIT 12",(sid,))
    recent=[{"event":category(e,EVENTS),"reason":category(r,ERRORS),"at":stamp(ts)} for e,r,ts in cur.fetchall()]
    cur.execute("SELECT event_type,metadata_json->>'reason',ts FROM efhc_core.ad_events WHERE session_id=%s AND (event_type IN ('client_failure','preload_failed','provider_error','timeout','no_fill','verification_failed') OR metadata_json->>'reason' IS NOT NULL) ORDER BY ts DESC,id DESC LIMIT 1",(sid,))
    row=cur.fetchone()
    failure=None if row is None else {"event":category(row[0],EVENTS),"reason":category(row[1],ERRORS),"at":stamp(row[2])}
    return recent,failure
def task_ads_meta(meta):
    raw=meta if isinstance(meta,dict) else {}
    return raw["ads"] if isinstance(raw.get("ads"),dict) else raw
def ad_daily_limit(ads):
    try:return min(100,max(1,int(ads.get("daily_limit",10))))
    except (TypeError,ValueError,OverflowError):return 10
stage="IMPORT_DATABASE"
def read():
    global stage
    from app.release.database_connection import connect
    result={"cutoff":CUT}
    stage="CONNECT_DATABASE"
    with connect() as conn:
        conn.set_session(readonly=True,autocommit=False)
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='8s'")
            stage="PROVIDER_CONFIG"
            cur.execute("""SELECT enabled,miniapp_enabled,rewarded_enabled,
              COALESCE(NULLIF(config_json->>'reward_block_id',''),public_config_json->>'reward_block_id'),
              moderation_status,health_status,last_success_at,last_error_at,last_error_code,updated_at,
              CASE WHEN jsonb_typeof(countries_allow::jsonb)='array' THEN jsonb_array_length(countries_allow::jsonb) ELSE 0 END,
              CASE WHEN jsonb_typeof(countries_block::jsonb)='array' THEN jsonb_array_length(countries_block::jsonb) ELSE 0 END,
              CASE WHEN jsonb_typeof(languages_allow::jsonb)='array' THEN jsonb_array_length(languages_allow::jsonb) ELSE 0 END,
              CASE WHEN jsonb_typeof(languages_block::jsonb)='array' THEN jsonb_array_length(languages_block::jsonb) ELSE 0 END
              FROM efhc_core.ad_provider_configs WHERE code='adsgram'""")
            row=cur.fetchone()
            result["admin_provider"]=(None if row is None else {"enabled":row[0],"miniapp_enabled":row[1],
                "rewarded_enabled":row[2],"reward_block":block(row[3]),
                "moderation":category(row[4],{"pending","approved","rejected","active","moderation","unknown","not_required","not_submitted"}),
                "health":category(row[5],{"unknown","healthy","degraded","error","working","unavailable","disabled","not_configured","not_integrated","ok","failed"}),
                "last_success":stamp(row[6]),"last_error":stamp(row[7]),"last_error_code":category(row[8],ERRORS),
                "updated_at":stamp(row[9]),"filter_counts":list(row[10:14])})
            stage="TASK_CONFIG"
            cur.execute("SELECT active,meta,total_limit,performed_count FROM efhc_core.tasks WHERE type='watch_ad' ORDER BY id LIMIT 100")
            rows=cur.fetchall()
            tasks=[]
            for active,meta,total,performed in rows:
                ads=task_ads_meta(meta)
                if str(ads.get("primary_provider") or "").strip().lower()!="adsgram":continue
                placement=ads.get("placement") or ads.get("provider_placement")
                tasks.append({"active":bool(active),"format":category(str(ads.get("required_format") or "rewarded").strip().lower(),{"rewarded","interstitial","task"}),
                    "daily_limit":ad_daily_limit(ads),"total_limit_reached":total is not None and int(performed or 0)>=int(total),
                    "placement_override":block(placement)})
            result["adsgram_tasks"]=tasks
            stage="SESSION_COUNT"
            cur.execute("""SELECT count(*),count(*) FILTER (WHERE started_at >= %s::timestamptz),
                max(started_at) FROM efhc_core.ad_sessions
                WHERE primary_provider='adsgram' OR actual_provider='adsgram'""",(CUT,))
            total,post,latest=cur.fetchone()
            result.update(total_sessions=int(total),post_patch_sessions=int(post),latest_session_at=stamp(latest))
            stage="RECENT_SESSIONS"
            cur.execute("""SELECT session_id,status,primary_provider,actual_provider,
              started_at,updated_at,shown_at,completed_at,verified_at,rewarded_at,failure_code,test_mode,
              provider_public_config->>'block_id',provider_public_config->>'debug'
              FROM efhc_core.ad_sessions WHERE primary_provider='adsgram' OR actual_provider='adsgram'
              ORDER BY started_at DESC LIMIT 8""")
            recent=cur.fetchall()
            result["recent"]=[]
            stage="SESSION_EVENTS"
            for row in recent:
                sid,status,primary,actual,started,updated,shown,completed,verified,rewarded,error,test,bid,debug=row
                recent_events,last_failure=events(cur,sid)
                result["recent"].append({"status":category(status,STATUS),"actual_adsgram":actual=="adsgram",
                    "primary_adsgram":primary=="adsgram","started":stamp(started),"updated":stamp(updated),
                    "shown":stamp(shown),"completed":stamp(completed),"verified":stamp(verified),"rewarded":stamp(rewarded),
                    "failure":category(error,ERRORS),"test_mode":bool(test),"runtime_block":block(bid),
                    "runtime_debug":debug=="true","events":recent_events,"latest_failure_event":last_failure})
        conn.rollback()
    return result
try:
    result=read()
    result["probe_status"]="OK"
except Exception as exc:
    state=getattr(exc,"pgcode",None)
    result={"probe_status":"BLOCKED","stage":stage,
        "error_class":type(exc).__name__ if type(exc).__name__ in {"ImportError","ModuleNotFoundError","OperationalError","ProgrammingError","UndefinedColumn","UndefinedFunction","InvalidParameterValue","DatatypeMismatch","InsufficientPrivilege","QueryCanceled","ValueError","TypeError","KeyError","AttributeError","IndexError","DataError"} else "OTHER",
        "sqlstate":state if state in {"42703","42883","22023","42804","42501","57014","42P01","08006","28P01"} else None}
print("EFHC_ADSGRAM_PROBE "+json.dumps(result,separators=(",",":")))
'''

OBSERVE = r'''
observe_stage="LAYOUT"
def observe():
    global observe_stage
    active,env,project=layout()
    observe_stage="CONTAINERS"
    services,volume=containers(project)
    frontend=services["frontend"]; backend=services["backend"]
    observe_stage="OVERLAY_RECEIPT"
    safe(RECEIPT_PATH)
    receipt=read_metadata(RECEIPT_PATH)
    observe_stage="OVERLAY_PROOF"
    if (receipt.get("status")!="SUCCESS" or receipt.get("source")!=C["source_sha"] or
            receipt.get("public_sha")!=PUBLIC_SHA or receipt.get("new_image")!=frontend["image"] or
            live_csp()!=CSP_AFTER or current_compiled(frontend["id"])!=CSP_AFTER):
        raise ValueError("active CSP overlay not verified")
    observe_stage="BACKEND_EXEC"
    probe=docker("exec",backend["id"],"python","-c",PROBE_CODE,seconds=45,maxbytes=524288,allow_fail=True)
    if probe.returncode:
        return {"status":"READ_BLOCKED","stage":observe_stage,"error_class":"NONZERO_EXIT"}
    observe_stage="BACKEND_RESPONSE"
    marker=b"EFHC_ADSGRAM_PROBE "
    rows=[line[len(marker):] for line in probe.stdout.splitlines() if line.startswith(marker)]
    if len(rows)!=1:
        return {"status":"READ_BLOCKED","stage":observe_stage,"error_class":"MISSING_MARKER"}
    result=json.loads(rows[0])
    if result.get("probe_status")!="OK":
        return dict(result,status="READ_BLOCKED",source=C["source_sha"],identity=IDENTITY,overlay_verified=True)
    observe_stage="BACKEND_LOGS"
    try:
        log=docker("logs","--since","2027-01-02T14:23:23Z","--tail","1000",backend["id"],
            seconds=15,maxbytes=2*1024*1024,allow_fail=True)
    except (ValueError,OSError,subprocess.SubprocessError):
        result.update(status="READ_OK",source=C["source_sha"],identity=IDENTITY,
            frontend_image=frontend["image"],overlay_verified=True,backend_route_counts={},backend_log_read_ok=False)
        return result
    # Only exact route categories and HTTP statuses, no URI, session ID or log content returned.
    counts={}
    for line in log.stdout.decode("utf8",errors="replace").splitlines():
        match=re.search(r'\b(POST|GET) /api/ads/(session(?:/[0-9a-f-]{36}/(?:event|shown|complete))?)(?:\?[^ ]*)? HTTP/[0-9.]+"?\s+(\d{3})\b',line)
        if not match:continue
        path=match.group(2)
        category=path.split("/")[-1]
        key=match.group(1)+":"+category+":"+match.group(3)
        counts[key]=counts.get(key,0)+1
    result.update(status="READ_OK",source=C["source_sha"],identity=IDENTITY,
        frontend_image=frontend["image"],overlay_verified=True,backend_route_counts=counts,
        backend_log_read_ok=log.returncode==0)
    return result
def safe_observe():
    try:return observe()
    except Exception as exc:
        return {"status":"READ_BLOCKED","stage":observe_stage,
            "error_class":type(exc).__name__ if type(exc).__name__ in {"ValueError","OSError","FileNotFoundError","PermissionError","TimeoutExpired","JSONDecodeError","TypeError","KeyError"} else "OTHER"}
'''

PACK = r'''
import base64,zlib
def pack_result(value):
    # The SSH transport accepts at most 4096 stdout bytes. Preserve newest
    # attempt and its independent latest failure event before any reduction.
    value=dict(value)
    value["bounded_history"]=False
    def encoded():
        raw=json.dumps(value,separators=(",",":")).encode("utf8")
        return base64.b64encode(zlib.compress(raw,9)).decode("ascii")
    while True:
        payload=encoded()
        if len(payload)<=3500:return {"encoding":"zlib-base64","payload":payload}
        value["bounded_history"]=True
        recent=value.get("recent",[])
        if len(recent)>1:
            value["recent"]=recent[:-1]
            continue
        if recent and len(recent[0].get("events",[]))>1:
            recent[0]["events"]=recent[0]["events"][:-1]
            continue
        tasks=value.get("adsgram_tasks",[])
        if len(tasks)>1:
            value.setdefault("adsgram_task_count",len(tasks))
            value["adsgram_tasks"]=tasks[:1]
            continue
        if value.get("backend_route_counts"):
            value["backend_route_counts"]={}
            value["backend_log_counts_omitted"]=True
            continue
        raise ValueError("bounded diagnostic core")
'''

def decode_result(raw):
    envelope=json.loads(raw)
    if set(envelope)!={"encoding","payload"} or envelope["encoding"]!="zlib-base64" or not isinstance(envelope["payload"],str) or len(envelope["payload"])>3500:
        raise ValueError("bounded diagnostic envelope")
    decoder=zlib.decompressobj()
    value=decoder.decompress(base64.b64decode(envelope["payload"],validate=True),524289)
    if len(value)>524288 or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError("bounded diagnostic payload")
    result=json.loads(value)
    if type(result) is not dict:raise ValueError("diagnostic object")
    return result

def start(control,raw):
    try:
        c,_=series.configured_candidate(raw)
        pins={"C":c,"IDENTITY":series.TARGET_IDENTITY,"PUBLIC_SHA":csp.PUBLIC_SHA,
            "SOURCE_BLOBS":csp.SOURCE_BLOBS,"BEFORE_SHA":csp.BEFORE_SHA,"AFTER_SHA":csp.AFTER_SHA,
            "EXPECTED_WORKER":series.EXPECTED_WORKER,"APPROVED_OLD_IMAGE":csp.APPROVED_OLD_IMAGE,
            "CSP_BEFORE":csp.CSP_BEFORE,"CSP_AFTER":csp.CSP_AFTER,"PROBE_CODE":PROBE}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        def watch():
            try:
                script=prefix+recovery.recovery_paths(prior.COMMON)+csp.REMOTE+OBSERVE+PACK+"\nprint(json.dumps(pack_result(safe_observe()),separators=(\",\",\":\")))\n"
                data=decode_result(prior.transport_for(control).call(recovery.fixed_command(script),b"",120))
                if data.get("status") not in {"READ_OK","READ_BLOCKED"}:raise ValueError("status")
                recovery.publish("BRIDGE_ADSGRAM_ATTEMPTS",data)
            except Exception as exc:
                recovery.publish("BRIDGE_ADSGRAM_ATTEMPTS",{"status":"READ_BLOCKED","stage":"TRANSPORT_OR_RESPONSE","error_class":type(exc).__name__ if type(exc).__name__ in {"ValueError","OSError","TimeoutExpired","JSONDecodeError","KeyError","TypeError"} else "OTHER"})
        threading.Thread(target=watch,daemon=True).start()
    except Exception:print("BRIDGE_ADSGRAM_ATTEMPTS_BLOCKED",flush=True)
