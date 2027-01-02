"""Read-only exact AdsGram reward preflight, no provider/DB call."""
import json
import threading
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series
from . import release_adsgram_csp_0007 as csp
from . import release_adsgram_guard_0007 as guard
from . import release_adsgram_media as media
from . import release_adsgram_attempt_diagnose as diagnostic

BACKEND_HASHES=(
    "1ba6679cd4446883500ddc36a4a4c90f198cf16e7c2307dfa380afc32be80fba",
    "490c385533f557a953aab4b522daac51051e696a86201c2fb637ebf8fbd8640a",
    "69768d05e80aea3e61dccf5dd14f38abe02509ccdc6728e63d76925c4cf29329",
)
SCHEDULER_HASHES=(
    "f6d8f34c61a3488e8a2c10d3d5ffdcc1da9399d0c795efd43beaf0683938badf",
    "dcc150dd69631d11b511e86174e95f16ada0580e853c16584fd2a451ba1002db",
    BACKEND_HASHES[2],
)
FILE_PATHS=("backend/app/integrations/ads/adsgram.py",
    "backend/app/services/ads/ad_manager.py","backend/app/crud/ads_manager_crud.py")
READ_FILES=r"""
import hashlib,json,os,stat,sys
rows=[]
for relative in json.loads(sys.argv[1]):
    path="/app/"+relative
    st=os.lstat(path)
    if not stat.S_ISREG(st.st_mode) or st.st_size>131072:raise ValueError("source")
    raw=open(path,"rb").read()
    compile(raw,path,"exec")
    rows.append({"sha256":hashlib.sha256(raw).hexdigest(),"uid":st.st_uid,"gid":st.st_gid,
        "mode":stat.S_IMODE(st.st_mode)})
print(json.dumps(rows,separators=(",",":")))
"""
REMOTE=r'''
def read_source_metadata(container):
    raw=docker("exec",container,"python","-B","-c",READ_FILES,json.dumps(FILE_PATHS),
        seconds=45,maxbytes=4096).stdout
    values=json.loads(raw)
    if len(values)!=3 or any(set(row)!={"sha256","uid","gid","mode"} or
            not re.fullmatch(r"[a-f0-9]{64}",row["sha256"]) or
            any(type(row[k]) is not int or row[k]<0 for k in ("uid","gid","mode"))
            for row in values):
        raise ValueError("source metadata shape")
    return values
def preflight():
    global observe_stage
    active,env,project=layout()
    services,volume=containers(project)
    frontend=services["frontend"];backend=services["backend"]
'''+diagnostic.MEDIA_PROOF+r'''
    observe_stage="SOURCE_PROOF"
    back=read_source_metadata(backend["id"])
    sched=read_source_metadata(services["scheduler"]["id"])
    if tuple(row["sha256"] for row in back)!=BACKEND_HASHES or tuple(row["sha256"] for row in sched)!=SCHEDULER_HASHES:
        raise ValueError("exact current backend and scheduler source")
    if compose_config_status(active,env,project,legacy=False)!="OK":
        raise ValueError("compose configuration")
    return {"status":"READ_OK","source":C["source_sha"],"identity":IDENTITY,
        "frontend_image":frontend["image"],"pwa":actual_pwa,"backend_image":backend["image"],
        "scheduler_image":services["scheduler"]["image"],"paths":FILE_PATHS,
        "backend_files":back,"scheduler_files":sched,"all_services_healthy":True}
def safe_preflight():
    try:return preflight()
    except Exception as exc:return {"status":"READ_BLOCKED","stage":observe_stage,"error_class":
        type(exc).__name__ if type(exc).__name__ in {"ValueError","OSError","FileNotFoundError","PermissionError","TimeoutExpired","JSONDecodeError","TypeError","KeyError"} else "OTHER"}
'''
def pins(raw):
    c,_=series.configured_candidate(raw)
    return {"C":c,"IDENTITY":series.TARGET_IDENTITY,"PUBLIC_SHA":csp.PUBLIC_SHA,
        "SOURCE_BLOBS":csp.SOURCE_BLOBS,"BEFORE_SHA":csp.BEFORE_SHA,"AFTER_SHA":csp.AFTER_SHA,
        "EXPECTED_WORKER":series.EXPECTED_WORKER,"APPROVED_OLD_IMAGE":csp.APPROVED_OLD_IMAGE,
        "CSP_BEFORE":csp.CSP_BEFORE,"CSP_AFTER":csp.CSP_AFTER,
        "GUARD_PUBLIC_HEAD":guard.PUBLIC_HEAD,"GUARD_PAGES_SHA":guard.PAGES_SHA,
        "GUARD_PRIOR_BACKEND":guard.BACKEND_IMAGE,
        "MEDIA_PUBLIC_HEAD":media.PUBLIC_HEAD,"MEDIA_PAGES_SHA":media.PAGES_SHA,
        "MEDIA_PRIOR_FRONT":media.PRIOR_FRONTEND,"MEDIA_PRIOR_PWA":media.PRIOR_PWA,
        "MEDIA_BACKEND":media.PRIOR_BACKEND,"MEDIA_PWA":diagnostic.MEDIA_PWA,
        "MEDIA_MANIFEST":diagnostic.MEDIA_MANIFEST,"MEDIA_WORKER":diagnostic.MEDIA_WORKER,
        "MEDIA_CONFIG_SHA":media.MEDIA_CONFIG_SHA,"MEDIA_PRODUCER_SHA":media.PRODUCER_AFTER,
        "MEDIA_CSP":media.MEDIA_CSP,"BACKEND_HASHES":BACKEND_HASHES,"SCHEDULER_HASHES":SCHEDULER_HASHES,
        "FILE_PATHS":FILE_PATHS,"READ_FILES":READ_FILES}
def start(control,raw):
    try:
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins(raw).items())
        def watch():
            try:
                script=prefix+recovery.recovery_paths(prior.COMMON)+csp.REMOTE+'\nobserve_stage="LAYOUT"\n'+REMOTE+"\nprint(json.dumps(safe_preflight(),separators=(\",\",\":\")))\n"
                result=json.loads(prior.transport_for(control).call(recovery.fixed_command(script),b"",120))
                recovery.publish("BRIDGE_ADSGRAM_REWARD_PREFLIGHT",result)
            except Exception:print("BRIDGE_ADSGRAM_REWARD_PREFLIGHT_UNKNOWN_NO_RETRY",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:print("BRIDGE_ADSGRAM_REWARD_PREFLIGHT_BLOCKED",flush=True)
