"""Read-only exact installed backend and frontend overlay preflight."""
import json
import threading
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series
from . import release_adsgram_csp_0007 as csp
from . import release_adsgram_sdk_0007 as sdk

FRONTEND_IMAGE="sha256:d49858c0397e9672776c01f4c87d5816fb493eb8032108f45a029b00d654b08d"
PWA="b018e1a6010b3d07ba5cc783"
OLD_BACKEND_BLOBS=("38f21e46aed93f604525188fa8754ae70df91001","146a1b2abc79daac2c2194d3aa6183f4eafdc718")
PROBE=r'''
import base64,json,os,stat,hashlib
paths=['/app/backend/app/integrations/ads/adsgram.py','/app/backend/app/services/ads/ad_manager.py']
result=[]
for path in paths:
 st=os.lstat(path)
 if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=131072:raise ValueError('source')
 raw=open(path,'rb').read()
 compile(raw,path,'exec')
 result.append({'uid':st.st_uid,'gid':st.st_gid,'mode':stat.S_IMODE(st.st_mode),
  'git_blob':hashlib.sha1(('blob '+str(len(raw))).encode()+b'\0'+raw).hexdigest(),
  'sha256':hashlib.sha256(raw).hexdigest(),
  'genesis_test_authority':b'ADS_TEST_SDK_REWARD_ENABLED' in raw or b'adsgram_sdk_genesis_test' in raw})
print(json.dumps(result,separators=(',',':')))
'''
REMOTE=r'''
def backend_files(image_or_cid,running=False):
    args=("exec",image_or_cid,"python") if running else ("run","--rm","--network","none","--entrypoint","python",image_or_cid)
    value=json.loads(docker(*args,"-B","-c",PROBE_CODE,seconds=60,maxbytes=4096).stdout)
    if type(value) is not list or len(value)!=2:raise ValueError("file inventory")
    for row in value:
        if (type(row) is not dict or set(row)!={"uid","gid","mode","git_blob","sha256","genesis_test_authority"}
            or any(type(row[k]) is not int or not 0<=row[k]<=65535 for k in ("uid","gid"))
            or row["mode"] not in (0o600,0o640,0o644)
            or not re.fullmatch(r"[a-f0-9]{40}",row["git_blob"]) or not re.fullmatch(r"[a-f0-9]{64}",row["sha256"])
            or row["genesis_test_authority"] is not False):raise ValueError("backend source proof")
    return value
def observe():
    active,env,project=layout()
    services,volume=containers(project)
    rp=root/("adsgram-sdk-"+C["series"]+"-"+PREVIOUS_HEAD[:12]+".json")
    safe(rp);receipt=read_metadata(rp)
    frontend=services["frontend"];backend=services["backend"];scheduler=services["scheduler"]
    actual_pwa=docker("exec",frontend["id"],"node","-e",
        "process.stdout.write(require('/app/frontend/public/pwa-build.json').build_id)",maxbytes=128).stdout.decode("ascii")
    if (receipt.get("status")!="SUCCESS" or receipt.get("source")!=C["source_sha"]
        or receipt.get("candidate_image")!=FRONTEND_IMAGE or receipt.get("new_pwa")!=PWA
        or frontend["image"]!=FRONTEND_IMAGE or actual_pwa!=PWA or live_csp()!=CSP_AFTER
        or current_compiled(frontend["id"])!=CSP_AFTER or image_id("efhc-frontend:"+C["source_sha"])!=FRONTEND_IMAGE):
        raise ValueError("verified current frontend")
    canonical=image_id("efhc-backend:"+C["source_sha"])
    if canonical!=backend["image"] or canonical!=scheduler["image"]:raise ValueError("backend image divergence")
    files=backend_files(canonical)
    if [row["git_blob"] for row in files]!=list(OLD_BACKEND_BLOBS) or files!=backend_files(backend["id"],True) or files!=backend_files(scheduler["id"],True):
        raise ValueError("signed backend bytes differ")
    return {"status":"READ_OK","source":C["source_sha"],"frontend_image":FRONTEND_IMAGE,"pwa":PWA,
        "backend_image":backend["image"],"scheduler_image":scheduler["image"],"canonical_backend_image":canonical,
        "backend_files":files,"all_services_healthy":True,
        "compose_config":compose_config_status(active,env,project,legacy=False)}
'''
def start(control,raw):
    try:
        c,_=series.configured_candidate(raw)
        pins={"C":c,"IDENTITY":series.TARGET_IDENTITY,"PUBLIC_SHA":csp.PUBLIC_SHA,
            "SOURCE_BLOBS":csp.SOURCE_BLOBS,"BEFORE_SHA":csp.BEFORE_SHA,"AFTER_SHA":csp.AFTER_SHA,
            "EXPECTED_WORKER":series.EXPECTED_WORKER,"APPROVED_OLD_IMAGE":csp.APPROVED_OLD_IMAGE,
            "CSP_BEFORE":csp.CSP_BEFORE,"CSP_AFTER":csp.CSP_AFTER,"PREVIOUS_HEAD":sdk.PUBLIC_HEAD,
            "FRONTEND_IMAGE":FRONTEND_IMAGE,"PWA":PWA,"OLD_BACKEND_BLOBS":OLD_BACKEND_BLOBS,"PROBE_CODE":PROBE}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        def watch():
            try:
                script=prefix+recovery.recovery_paths(prior.COMMON)+csp.REMOTE+REMOTE+"\nprint(json.dumps(observe(),separators=(\",\",\":\")))\n"
                value=json.loads(prior.transport_for(control).call(recovery.fixed_command(script),b"",180))
                if value.get("status")!="READ_OK":raise ValueError("status")
                recovery.publish("BRIDGE_ADSGRAM_GUARD_PREFLIGHT",value)
            except Exception as exc:
                recovery.publish("BRIDGE_ADSGRAM_GUARD_PREFLIGHT",{"status":"READ_BLOCKED","error_class":type(exc).__name__ if type(exc).__name__ in {"ValueError","OSError","TimeoutExpired","JSONDecodeError"} else "OTHER"})
        threading.Thread(target=watch,daemon=True).start()
    except Exception:print("BRIDGE_ADSGRAM_GUARD_PREFLIGHT_BLOCKED",flush=True)
