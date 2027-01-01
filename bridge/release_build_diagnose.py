"""Bounded read-only BuildKit failure reconciliation for exact approved update."""
import json
import re
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as update

# Actual native operation window, slightly padded on each side.
START="2027-01-01T19:49:15Z"
END="2027-01-01T19:51:00Z"
REMOTE=update.COMMON+r'''
import datetime,selectors
def bounded(args,limit=1024*1024,timeout=25):
    proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,env=COMMAND_ENV,close_fds=True)
    data=bytearray()
    deadline=time.monotonic()+timeout
    try:
        with selectors.DefaultSelector() as select:
            select.register(proc.stdout,selectors.EVENT_READ)
            while True:
                left=deadline-time.monotonic()
                if left<=0 or not select.select(left):raise ValueError("timeout")
                chunk=os.read(proc.stdout.fileno(),min(65536,limit+1-len(data)))
                if not chunk:break
                data.extend(chunk)
                if len(data)>limit:raise ValueError("bound")
        return proc.wait(timeout=max(0.01,deadline-time.monotonic())),bytes(data)
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
        proc.stdout.close()
def iso(value):
    return datetime.datetime.fromisoformat(value.replace("Z","+00:00"))
def records(raw):
    try:
        rows=json.loads(raw)
    except ValueError:
        rows=[json.loads(line) for line in raw.splitlines() if line]
    if isinstance(rows,dict):rows=[rows]
    if not isinstance(rows,list) or len(rows)>100:raise ValueError("history bound")
    selected=[]
    for row in rows:
        if not isinstance(row,dict):raise ValueError("history row")
        ref=row.get("ID",row.get("Ref",""))
        created=row.get("CreatedAt","")
        if not isinstance(ref,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{8,128}",ref):
            continue
        try:
            if not iso(START)<=iso(created)<=iso(END):continue
        except (TypeError,ValueError,AttributeError):continue
        name=row.get("Name","").casefold()
        status=row.get("Status","").casefold()
        kind="frontend" if "frontend" in name else "backend" if any(x in name for x in ("backend","scheduler","migrate")) else "other"
        state="failed" if any(x in status for x in ("error","fail")) else "canceled" if "cancel" in status else "completed" if any(x in status for x in ("complete","success")) else "unknown"
        selected.append((ref,kind,state))
    return selected
def classify(data,kind):
    text=data.decode("utf-8","replace")
    lower=text.lower()
    if kind=="other" and any(x in lower for x in ("dockerfile.frontend","npm run build","build-release-pwa.mjs","next build")):
        kind="frontend"
    pats=(
        ("NO_SPACE",("no space left on device","enospc")),
        ("OOM",("heap out of memory","oom-kill","out of memory","exit code: 137","exit code 137","sigkill")),
        ("NPM_LOCK_MISMATCH",("npm ci can only install","package.json and package-lock.json","invalid: lock file")),
        ("REGISTRY_RATE_LIMIT",("toomanyrequests","too many requests","429 too many","http 429")),
        ("NETWORK_REGISTRY",("eai_again","econnreset","etimedout","err_socket_timeout","no such host","temporary failure in name resolution","i/o timeout","network is unreachable","fetch failed")),
        ("MODULE_MISSING",("module not found","cannot find module","can't resolve","cannot resolve module")),
        ("TYPESCRIPT",("type error:","typescript error","type checking failed")),
        ("NEXT_EXPORT",("error occurred prerendering","export encountered an error","failed to collect page data","static page generation failed")),
        ("PWA_SOURCE_ROUTE_REVIEW",("efhc_release_pwa_public_source_route_review",)),
        ("PWA_BUILD",("build-release-pwa.mjs",)),
        ("BUILD_FAILED",("failed to solve","failed to compile","exit code","npm error","error:")),
    )
    tail=lower[-65536:]
    reason="UNKNOWN"
    for code,needles in pats:
        if any(needle in tail for needle in needles):
            reason=code;break
    # Only an ordinary checked-in frontend source path and optional line.
    path="";line=0
    if reason in {"TYPESCRIPT","MODULE_MISSING","NEXT_EXPORT","BUILD_FAILED"}:
        hits=re.findall(r"(?:^|[\s])(?:\./|frontend/)?(src/[A-Za-z0-9_./-]+\.(?:tsx?|jsx?|mjs))(?::([0-9]{1,5}))?",text[-65536:])
        if hits:
            path,line=hits[-1]
            if len(path)>180 or ".." in path.split("/"):path="";line=0
            else:line=int(line or 0)
    return {"kind":kind,"reason":reason,"path":path,"line":line}
def verify_state():
    active_is(PRIOR_VERSION,PRIOR_SOURCE)
    st=release/"update.state";safe(st)
    if st.read_text().splitlines()!=["FAILED_BEFORE_COMMIT","from="+PRIOR_VERSION,"to="+C["version"]]:
        raise ValueError("phase")
    path=state/"state.json";safe(path)
    if path.stat().st_size>4*1024*1024:raise ValueError("journal")
    record=json.loads(path.read_bytes())["operations"][NEW_OP]
    if record.get("request")!=NEW_REQUEST or record.get("status")!="RECONCILE_REQUIRED":
        raise ValueError("journal")
def diagnose():
    try:verify_state()
    except Exception:return {"status":"STATE_CHANGED"}
    oom=None
    try:
        rc,data=bounded(["/usr/bin/journalctl","-k","--since","2027-01-01 19:49:15 UTC","--until","2027-01-01 19:51:00 UTC","--no-pager","--output=cat"],131072,10)
        if rc==0:oom=any(x in data.lower() for x in (b"oom-kill",b"out of memory",b"killed process"))
    except Exception:pass
    try:
        rc,raw=bounded(["/usr/bin/docker","buildx","history","ls","--filter","startedAt>"+START,
            "--filter","startedAt<"+END,"--format","json"],262144,15)
        if rc:raise ValueError("history unavailable")
        rows=records(raw)
        found={"frontend":0,"backend":0,"other":0}
        failures=[]
        for ref,kind,state in rows:
            found[kind]+=1
            if state not in {"failed","canceled"}:continue
            if len(failures)>=4:break
            try:
                rc,log=bounded(["/usr/bin/docker","buildx","history","logs","--progress","plain",ref])
                result=classify(log,kind);result["state"]=state;failures.append(result)
            except Exception:
                failures.append({"kind":kind,"reason":"LOG_UNAVAILABLE","path":"","line":0,"state":state})
        return {"status":"CONFIRMED" if rows else "NO_RECORD","records":found,"failures":failures,"kernel_oom":oom}
    except Exception:return {"status":"HISTORY_UNAVAILABLE","kernel_oom":oom}
import time
print(json.dumps(diagnose(),separators=(",",":")))
'''
REASONS={"NO_SPACE","OOM","NPM_LOCK_MISMATCH","REGISTRY_RATE_LIMIT","NETWORK_REGISTRY",
         "MODULE_MISSING","TYPESCRIPT","NEXT_EXPORT","PWA_SOURCE_ROUTE_REVIEW","PWA_BUILD","BUILD_FAILED","UNKNOWN","LOG_UNAVAILABLE"}
def validate(data):
    if data=={"status":"STATE_CHANGED"}:return data
    if not isinstance(data,dict) or data.get("status") not in {"CONFIRMED","NO_RECORD","HISTORY_UNAVAILABLE"}:
        raise ValueError("status")
    if data.get("kernel_oom") is not None and type(data.get("kernel_oom")) is not bool:raise ValueError("oom")
    if data["status"]=="HISTORY_UNAVAILABLE":
        if set(data)!={"status","kernel_oom"}:raise ValueError("fields")
        return data
    if set(data)!={"status","records","failures","kernel_oom"}:raise ValueError("fields")
    if set(data["records"])!={"frontend","backend","other"} or any(type(v) is not int or not 0<=v<=100 for v in data["records"].values()):
        raise ValueError("records")
    if not isinstance(data["failures"],list) or len(data["failures"])>4:raise ValueError("failures")
    for row in data["failures"]:
        if (set(row)!={"kind","reason","path","line","state"} or row["kind"] not in {"frontend","backend","other"}
            or row["reason"] not in REASONS or row["state"] not in {"failed","canceled"}
            or not isinstance(row["path"],str) or len(row["path"])>180
            or (row["path"] and (not re.fullmatch(r"src/[A-Za-z0-9_./-]+\.(?:tsx?|jsx?|mjs)",row["path"]) or ".." in row["path"].split("/")))
            or type(row["line"]) is not int or not 0<=row["line"]<=99999):
            raise ValueError("failure")
    return data

def start(control,raw):
    try:
        c,receipt=update.config(raw)
        if not update.is_additive(c):raise ValueError("exact target")
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"START":START,"END":END,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        data=json.loads(prior.transport_for(control).call(recovery.fixed_command(prefix+REMOTE),b"",180))
        recovery.publish("BRIDGE_RELEASE_BUILD_DIAGNOSE",validate(data))
    except Exception:
        recovery.publish("BRIDGE_RELEASE_BUILD_DIAGNOSE",{"status":"UNKNOWN"})
