"""Read-only installed-series backup metadata and redacted HTTP diagnostics."""
import json
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_next as series
from . import release_series_install as install
from . import release_ton_health_diagnose as health

REMOTE=health.REMOTE+r'''
import stat
from collections import Counter

BACKUP_NAME=re.compile(r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9]{1,64}\.tar\.gz\.enc")
ROUTES={
    "/api/admin/backups":"list",
    "/api/admin/backups/jobs":"job",
    "/api/admin/backups/download-ticket":"ticket",
    "/api/admin/backups/export-download":"download",
}
ACCESS=re.compile(r"\buvicorn\.access\s*\|.*?\|\s*(GET|HEAD|POST|OPTIONS)\s+([A-Za-z0-9_/<>{}.-]+)\s+([1-5][0-9][0-9])\b")
def cmd(args,timeout=20,limit=8192):
    out=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,check=True,timeout=timeout,env=COMMAND_ENV,
        close_fds=True).stdout
    if len(out)>limit:raise ValueError("bounded metadata")
    return out
def active_backend(project):
    raw=cmd(["/usr/bin/docker","ps","--filter","label=com.docker.compose.project="+project,
        "--filter","label=com.docker.compose.service=backend","--format","{{.ID}}"])
    lines=raw.decode("ascii").splitlines()
    if len(lines)!=1 or not re.fullmatch(r"[0-9a-f]{12,64}",lines[0]):
        raise ValueError("backend identity")
    return lines[0]
def logs_summary(backend):
    raw=subprocess.run(["/usr/bin/docker","logs","--since","2027-01-02T02:33:48Z",
        "--tail","4000",backend],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,check=True,timeout=20,env=COMMAND_ENV,
        close_fds=True).stdout
    if len(raw)>8*1024*1024:raise ValueError("bounded logs")
    counts=Counter();unknown=0
    for line in raw.decode("utf-8","replace").splitlines():
        m=ACCESS.search(line)
        if m is None:continue
        method,path,status=m.groups()
        label=ROUTES.get(path)
        if label is None and path.startswith("/api/admin/backups/jobs/"):
            label="job_status"
        if label is not None:
            counts[(label,method,int(status))]+=1
        elif method=="HEAD" and path=="<unknown>" and status=="405":
            unknown+=1
    return {"request_counts":[{"route":r,"method":m,"status":s,"count":n}
        for (r,m,s),n in sorted(counts.items())],
        "unattributed_head_405":unknown}

BACKEND_PROBE=r"""
import json,re,stat,os,httpx
name=re.compile(r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9]{1,64}\.tar\.gz\.enc")
digest=re.compile(r"[0-9a-f]{64}")
result={"container_socket":False,"list_status":None,"generation_count":None,
    "latest_size_bytes":None,"full_head_status":None,"full_headers_match":None,
    "public_head_status":None}
try:
    result["container_socket"]=stat.S_ISSOCK(os.lstat("/run/efhc-storage/backup.sock").st_mode)
    with httpx.Client(transport=httpx.HTTPTransport(uds="/run/efhc-storage/backup.sock",retries=0),
        base_url="http://efhc-backup",trust_env=False,follow_redirects=False,
        timeout=httpx.Timeout(35.0,connect=3.0),headers={"Accept-Encoding":"identity"}) as c:
        # Broker history reads metadata only. Do not call jobs/status: those
        # methods can clean stale artifacts. Never issue GET for file bytes.
        with c.stream("GET","/backup/backups") as response:
            result["list_status"]=response.status_code
            if response.status_code==200:
                raw=bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw)>65536:raise ValueError("metadata")
                items=json.loads(raw)["items"]
                if not isinstance(items,list) or len(items)>10:raise ValueError("metadata")
                result["generation_count"]=len(items)
        if result["generation_count"]:
            item=items[0]
            identifier=item["id"];size=item["size_bytes"];checksum=item["sha256"]
            if not isinstance(identifier,str) or not name.fullmatch(identifier):raise ValueError("name")
            if type(size) is not int or size<=0 or not isinstance(checksum,str) or not digest.fullmatch(checksum):
                raise ValueError("metadata")
            result["latest_size_bytes"]=size
            head=c.head("/backup/backups/"+identifier+"/full")
            result["full_head_status"]=head.status_code
            result["full_headers_match"]=head.status_code==200 and (
                head.headers.get("Content-Length")==str(size)
                and head.headers.get("X-Checksum-SHA256")==checksum
                and head.headers.get("Content-Type")=="application/octet-stream"
                and head.headers.get("Content-Disposition")==('attachment; filename="'+identifier+'"'))
except Exception:
    pass
try:
    # Guaranteed-invalid synthetic token; HEAD only, no grant redemption or bytes.
    with httpx.Client(trust_env=False,follow_redirects=False,timeout=5.0) as c:
        host=os.environ.get("API_DOMAIN","").strip()
        headers={"Host":host} if re.fullmatch(r"[A-Za-z0-9.-]{1,253}",host) else {}
        result["public_head_status"]=c.head("http://127.0.0.1:8000/api/admin/backups/export-download",
            params={"download_token":"A"*43},headers=headers).status_code
except Exception:
    pass
print(json.dumps(result,separators=(",",":")))
"""
def backup_metadata(project,backend):
    socket_path=Path("/run/efhc-storage")/project/"backup.sock"
    try:
        info=socket_path.lstat()
        socket_ok=stat.S_ISSOCK(info.st_mode) and info.st_uid==0 and stat.S_IMODE(info.st_mode)==0o660
    except OSError:socket_ok=False
    unit=subprocess.run(["/usr/bin/systemctl","is-active","efhc-backup-broker.service"],
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        timeout=5,env=COMMAND_ENV,close_fds=True)
    disk_count=0;metadata_ok=0
    for path in (release/"backups").iterdir():
        if BACKUP_NAME.fullmatch(path.name):
            disk_count+=1
            try:
                a=path.lstat();b=path.with_suffix(path.suffix+".sha256").lstat()
                if (stat.S_ISREG(a.st_mode) and stat.S_ISREG(b.st_mode)
                    and a.st_uid==b.st_uid==0
                    and not (stat.S_IMODE(a.st_mode)&0o077)
                    and not (stat.S_IMODE(b.st_mode)&0o077)
                    and a.st_size>0 and 0<b.st_size<=512):metadata_ok+=1
            except OSError:pass
    raw=cmd(["/usr/bin/docker","exec",backend,"python","-c",BACKEND_PROBE],timeout=50)
    return {"broker_active":unit.returncode==0 and unit.stdout.strip()==b"active",
        "host_socket_trusted":socket_ok,"disk_generation_count":disk_count,
        "disk_private_metadata_count":metadata_ok,**json.loads(raw)}
def diagnose_backup():
    try:
        _,engine=validate_install()
        stable=prove_live(engine)
        backend=active_backend(stable["project"])
        metadata=backup_metadata(stable["project"],backend)
        logs=logs_summary(backend)
        if prove_live(engine)!=stable or active_backend(stable["project"])!=backend:
            raise ValueError("physical identity")
        return {"status":"READ_OK",**metadata,**logs}
    except Exception:
        return {"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}
'''

ROUTES={"list","job","job_status","ticket","download"}
METHODS={"GET","HEAD","POST","OPTIONS"}
FIELDS={"status","broker_active","host_socket_trusted","disk_generation_count",
    "disk_private_metadata_count","container_socket","list_status","generation_count",
    "latest_size_bytes","full_head_status","full_headers_match","public_head_status",
    "request_counts","unattributed_head_405"}
def validate(data):
    if data=={"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}:return data
    if not isinstance(data,dict) or set(data)!=FIELDS or data["status"]!="READ_OK":
        raise ValueError("reply shape")
    for key in ("broker_active","host_socket_trusted","container_socket"):
        if type(data[key]) is not bool:raise ValueError("flag")
    if data["full_headers_match"] is not None and type(data["full_headers_match"]) is not bool:
        raise ValueError("flag")
    for key in ("disk_generation_count","disk_private_metadata_count","unattributed_head_405"):
        if type(data[key]) is not int or not 0<=data[key]<=10000:raise ValueError("count")
    for key in ("generation_count","latest_size_bytes"):
        if data[key] is not None and (type(data[key]) is not int or data[key]<0):
            raise ValueError("count")
    for key in ("list_status","full_head_status","public_head_status"):
        if data[key] is not None and (type(data[key]) is not int or not 100<=data[key]<=599):
            raise ValueError("http status")
    rows=data["request_counts"]
    if not isinstance(rows,list) or len(rows)>400:raise ValueError("count list")
    for row in rows:
        if (not isinstance(row,dict) or set(row)!={"route","method","status","count"}
            or row["route"] not in ROUTES or row["method"] not in METHODS
            or type(row["status"]) is not int or not 100<=row["status"]<=599
            or type(row["count"]) is not int or not 1<=row["count"]<=4000):
            raise ValueError("count row")
    return data

def remote_program():
    return REMOTE+"\nprint(json.dumps(diagnose_backup(),separators=(\",\",\":\")))\n"

def start(control,raw):
    label="BRIDGE_RELEASE_BACKUP_DIAGNOSE"
    try:
        c,receipt=series.configured_candidate(raw)
        if c.get("series")!="0006":raise ValueError("exact installed series")
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":False,"RECOVERY":False,
            "PRIOR_VERSION":series.PRIOR["version"],"PRIOR_SOURCE":series.PRIOR["source_sha"],
            "PRIOR_ARTIFACT":series.PRIOR["sfx_sha256"],
            "PRIOR_OPERATION":series.operation_id(series.PRIOR["source_sha"],series.PRIOR["sfx_sha256"]),
            "WORKER_SHA":install.NEW_WORKER_SHA,"TARGET_NUMBERED":True,
            "PREVIOUS":series.PRIOR,"INSTALLED_CONFIRMED_AT":health.INSTALLED_CONFIRMED_AT}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        result=prior.transport_for(control).call(recovery.fixed_command(prefix+remote_program()),b"",150)
        recovery.publish(label,validate(json.loads(result)))
    except Exception:
        recovery.publish(label,{"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"})
