"""Read-only AdsGram attempt proof on exact installed numbered release and CSP overlay."""
import json
import threading
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series
from . import release_adsgram_csp_0007 as csp

PROBE = r'''
import json
from app.release.database_connection import connect
from app.services.ads.ad_manager import NORMALIZED_ERRORS,TERMINAL_STATUSES,CLIENT_TELEMETRY_EVENTS
from app.contracts.ads_task_policy import task_ads_meta,ad_daily_limit
CUT="2027-01-02T14:23:23Z"
ERRORS=set(NORMALIZED_ERRORS)|{"PLAYBACK_TIMEOUT","PLAYBACK_FAILED","REWARD_NOT_ALLOWED"}
STATUS=set(TERMINAL_STATUSES)|{"created","provider_selected","loading","shown","completed","verified","pending_verification"}
EVENTS=set(CLIENT_TELEMETRY_EVENTS)|{"session_created","provider_selected","provider_error","timeout","no_fill","shown","completed","verified","rewarded","client_complete","verification_failed","fraud_rejected","skipped","expired","reward_pending","ad_shown","client_completed","provider_verified","reward_granted"}
def category(v,allowed):
    return v if v in allowed else None if v is None else "OTHER"
def stamp(v):
    return v.isoformat() if v is not None else None
def block(v):
    v=str(v or "").strip()
    return {"present":bool(v),"expected":v=="69370","numeric":v.isascii() and v.isdecimal()}
def events(cur,sid):
    cur.execute("SELECT event_type,metadata_json->>'reason',ts FROM efhc_core.ad_events WHERE session_id=%s ORDER BY ts,id LIMIT 50",(sid,))
    return [{"event":category(e,EVENTS),"reason":category(r,ERRORS),"at":stamp(ts)} for e,r,ts in cur.fetchall()]
def read():
    result={"cutoff":CUT}
    with connect() as conn:
        conn.set_session(readonly=True,autocommit=False)
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='8s'")
            cur.execute("""SELECT enabled,miniapp_enabled,rewarded_enabled,
              COALESCE(NULLIF(config_json->>'reward_block_id',''),public_config_json->>'reward_block_id'),
              moderation_status,health_status,last_success_at,last_error_at,last_error_code,updated_at,
              json_array_length(COALESCE(countries_allow,'[]'::json)),
              json_array_length(COALESCE(countries_block,'[]'::json)),
              json_array_length(COALESCE(languages_allow,'[]'::json)),
              json_array_length(COALESCE(languages_block,'[]'::json))
              FROM efhc_core.ad_provider_configs WHERE code='adsgram'""")
            row=cur.fetchone()
            result["admin_provider"]=(None if row is None else {"enabled":row[0],"miniapp_enabled":row[1],
                "rewarded_enabled":row[2],"reward_block":block(row[3]),
                "moderation":category(row[4],{"pending","approved","rejected","active","moderation","unknown","not_required","not_submitted"}),
                "health":category(row[5],{"unknown","healthy","degraded","error","working","unavailable","disabled","not_configured","not_integrated","ok","failed"}),
                "last_success":stamp(row[6]),"last_error":stamp(row[7]),"last_error_code":category(row[8],ERRORS),
                "updated_at":stamp(row[9]),"filter_counts":list(row[10:14])})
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
            cur.execute("""SELECT count(*),count(*) FILTER (WHERE started_at >= %s::timestamptz),
                max(started_at) FROM efhc_core.ad_sessions
                WHERE primary_provider='adsgram' OR actual_provider='adsgram'""",(CUT,))
            total,post,latest=cur.fetchone()
            result.update(total_sessions=int(total),post_patch_sessions=int(post),latest_session_at=stamp(latest))
            cur.execute("""SELECT session_id,status,primary_provider,actual_provider,
              started_at,updated_at,shown_at,completed_at,verified_at,rewarded_at,failure_code,test_mode,
              provider_public_config->>'block_id',provider_public_config->>'debug'
              FROM efhc_core.ad_sessions WHERE primary_provider='adsgram' OR actual_provider='adsgram'
              ORDER BY started_at DESC LIMIT 8""")
            recent=cur.fetchall()
            result["recent"]=[]
            for row in recent:
                sid,status,primary,actual,started,updated,shown,completed,verified,rewarded,error,test,bid,debug=row
                result["recent"].append({"status":category(status,STATUS),"actual_adsgram":actual=="adsgram",
                    "primary_adsgram":primary=="adsgram","started":stamp(started),"updated":stamp(updated),
                    "shown":stamp(shown),"completed":stamp(completed),"verified":stamp(verified),"rewarded":stamp(rewarded),
                    "failure":category(error,ERRORS),"test_mode":bool(test),"runtime_block":block(bid),
                    "runtime_debug":debug=="true","events":events(cur,sid)})
        conn.rollback()
    return result
print(json.dumps(read(),separators=(",",":")))
'''

OBSERVE = r'''
def observe():
    active,env,project=layout();services,volume=containers(project)
    frontend=services["frontend"]; backend=services["backend"]
    safe(RECEIPT_PATH)
    receipt=read_metadata(RECEIPT_PATH)
    if (receipt.get("status")!="SUCCESS" or receipt.get("source")!=C["source_sha"] or
            receipt.get("public_sha")!=PUBLIC_SHA or receipt.get("new_image")!=frontend["image"] or
            live_csp()!=CSP_AFTER or current_compiled(frontend["id"])!=CSP_AFTER):
        raise ValueError("active CSP overlay not verified")
    raw=docker("exec",backend["id"],"python","-c",PROBE_CODE,seconds=45,maxbytes=524288).stdout
    result=json.loads(raw)
    log=docker("logs","--since","2027-01-02T14:23:23Z","--tail","1000",backend["id"],
        seconds=15,maxbytes=2*1024*1024,allow_fail=True)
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
'''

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
                script=prefix+recovery.recovery_paths(prior.COMMON)+csp.REMOTE+OBSERVE+"\nprint(json.dumps(observe(),separators=(\",\",\":\")))\n"
                data=json.loads(prior.transport_for(control).call(recovery.fixed_command(script),b"",120))
                if data.get("status")!="READ_OK":raise ValueError("status")
                recovery.publish("BRIDGE_ADSGRAM_ATTEMPTS",data)
            except Exception:print("BRIDGE_ADSGRAM_ATTEMPTS_UNKNOWN",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:print("BRIDGE_ADSGRAM_ATTEMPTS_BLOCKED",flush=True)
