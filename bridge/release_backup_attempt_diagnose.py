"""Exact installed-series backup attempt evidence; never creates/redeems tickets."""
import json
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_next as series
from . import release_series_install as install
from . import release_ton_health_diagnose as health
from . import release_backup_diagnose as backup

REMOTE=backup.REMOTE+r'''
from datetime import datetime,timedelta,timezone
WINDOWS={
    "previous_0005":("2027-01-01T22:26:00Z","2027-01-01T22:36:00Z"),
    "installed_0006":("2027-01-02T02:33:48Z","2027-01-02T02:43:00Z"),
}
SERVICES=("backend","frontend","proxy")
ERROR_CODES={
    "BACKUP_OWNER_REQUIRED","BACKUP_AUDIT_UNAVAILABLE","BACKUP_BROKER_INVALID",
    "BACKUP_ARTIFACT_INVALID","BACKUP_TICKET_INVALID","BACKUP_NOT_FOUND",
    "BACKUP_NOT_READY","BACKUP_TICKET_ALREADY_REQUESTED","BACKUP_TICKET_CAPACITY",
    "BACKUP_UNAVAILABLE","BACKUP_SOURCE_INVALID",
}
def utcnow():
    return datetime.now(timezone.utc)
def windows():
    now=utcnow()
    return {**WINDOWS,"recent_retry":((now-timedelta(minutes=20)).isoformat(),now.isoformat())}
def audit_counts(stable):
    sql="""
    BEGIN TRANSACTION READ ONLY;
    WITH windows(label,lo,hi) AS (VALUES
      ('previous_0005','2027-01-01T22:26:00Z'::timestamptz,'2027-01-01T22:36:00Z'::timestamptz),
      ('installed_0006','2027-01-02T02:33:48Z'::timestamptz,'2027-01-02T02:43:00Z'::timestamptz),
      ('recent_retry',CURRENT_TIMESTAMP-INTERVAL '20 minutes',CURRENT_TIMESTAMP))
    SELECT json_object_agg(w.label,json_build_object(
      'export_count',(SELECT count(*) FROM efhc_admin.admin_action_log a
        WHERE a.target_type='backup' AND a.action='backup_export_requested'
        AND a.created_at>=w.lo AND a.created_at<w.hi),
      'job_count',(SELECT count(*) FROM efhc_admin.admin_action_log a
        WHERE a.target_type='backup' AND a.action='backup_job_requested'
        AND a.created_at>=w.lo AND a.created_at<w.hi),
      'export_times',COALESCE((SELECT json_agg(x.created_at ORDER BY x.created_at)
        FROM (SELECT created_at FROM efhc_admin.admin_action_log a
          WHERE a.target_type='backup' AND a.action='backup_export_requested'
          AND a.created_at>=w.lo AND a.created_at<w.hi
          ORDER BY created_at LIMIT 20) x),'[]'::json)))
    FROM windows w;
    ROLLBACK;
    """
    raw=cmd(["/usr/bin/docker","exec",stable["db_container"],"sh","-ceu",
        'export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=8000"; exec psql -X -q -v ON_ERROR_STOP=1 -Atc "$1"',
        "efhc-read",sql],timeout=20,limit=4096)
    return json.loads(raw)
def route_label(path):
    if path=="/admin/access" or path=="/api/admin/access":return "admin_access"
    for prefix in ("","/api"):
        if path.startswith(prefix+"/admin/backups"):
            normalized=path[len(prefix):]
            fixed={"/admin/backups":"list","/admin/backups/jobs":"job",
                "/admin/backups/download-ticket":"ticket",
                "/admin/backups/export-download":"download"}
            if normalized in fixed:return fixed[normalized]
            if re.fullmatch(r"/admin/backups/jobs/(?:\{[A-Za-z_]+\}|[A-Za-z0-9-]+)",normalized):
                return "job_status"
    return None
def summarize_lines(raw):
    requests=Counter();unknown=Counter();errors=Counter()
    lines=raw.decode("utf-8","replace").splitlines()
    for line in lines:
        match=ACCESS.search(line)
        if match:
            method,path,status=match.groups();label=route_label(path)
            if label is not None:requests[(label,method,int(status))]+=1
            elif path=="<unknown>":unknown[(method,int(status))]+=1
        for code in ERROR_CODES:
            if re.search(r"\b"+code+r"\b",line):errors[code]+=1
    return len(lines),requests,unknown,errors
def containers_for(project,service,all_rows=False):
    args=["/usr/bin/docker","ps"]
    if all_rows:args.append("-a")
    args.extend(["--filter","label=com.docker.compose.project="+project,
        "--filter","label=com.docker.compose.service="+service,"--format","{{.ID}}"])
    rows=cmd(args,limit=1024).decode("ascii").splitlines()
    if len(rows)>8 or any(not re.fullmatch(r"[a-f0-9]{12,64}",r) for r in rows):
        raise ValueError("container identity")
    return rows
def log_windows(stable):
    result={}
    ids={service:containers_for(stable["project"],service,True) for service in SERVICES}
    for label,(lo,hi) in windows().items():
        group={}
        for service in SERVICES:
            requests=Counter();unknown=Counter();errors=Counter();lines=0
            truncated=len(ids[service])>3;unavailable=0
            for identifier in ids[service][:3]:
                try:
                    raw=subprocess.run(["/usr/bin/docker","logs","--timestamps",
                        "--since",lo,"--until",hi,"--tail","2000",identifier],
                        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                        check=True,timeout=12,env=COMMAND_ENV,close_fds=True).stdout
                    if len(raw)>4*1024*1024:raise ValueError("bounded log")
                    n,r,u,e=summarize_lines(raw);lines+=n
                    truncated=truncated or n>=2000
                    requests.update(r);unknown.update(u);errors.update(e)
                except (OSError,ValueError,subprocess.SubprocessError):unavailable+=1
            group[service]={"containers_seen":len(ids[service]),"lines_read":lines,
                "possibly_truncated":truncated,"unavailable":unavailable,
                "requests":[{"route":r,"method":m,"status":s,"count":n}
                    for (r,m,s),n in sorted(requests.items())],
                "unattributed":[{"method":m,"status":s,"count":n}
                    for (m,s),n in sorted(unknown.items())],
                "error_codes":[{"code":c,"count":n} for c,n in sorted(errors.items())]}
        result[label]=group
    return result
FRONTEND_MARKERS=r"""
const fs=require("fs"),path=require("path");
let result={page_bundle_found:false,origin_guard:false,scope_guard:false,
  native_handoff:false,catch_message:false};
try{
 const dir=path.join(process.cwd(),".next/static/chunks/pages/admin");
 const names=fs.readdirSync(dir).filter(n=>/^backup(?:-[A-Za-z0-9_-]+)?\.js$/.test(n));
 if(names.length!==1)throw Error("page");
 const file=path.join(dir,names[0]);
 if(fs.statSync(file).size>8*1024*1024)throw Error("bound");
 const text=fs.readFileSync(file,"utf8");
 result.page_bundle_found=true;
 result.origin_guard=text.includes("BACKUP_INVALID_RESPONSE_ORIGIN");
 result.scope_guard=text.includes("BACKUP_DOWNLOAD_SCOPE_UNPROVEN");
 result.native_handoff=text.includes("downloadFile");
 result.catch_message=text.includes("Не удалось начать скачивание");
}catch{}
console.log(JSON.stringify(result));
"""
def header_probe(host,path):
    # No token, bearer, request body, ticket creation or GET file bytes.
    # Local Caddy TLS routing, with real host SNI/certificate validation.
    try:
        raw=cmd(["/usr/bin/curl","--silent","--show-error","--head",
            "--max-time","8","--noproxy","*","--resolve",host+":443:127.0.0.1",
            "--dump-header","-","--output","/dev/null","https://"+host+path],
            timeout=10,limit=16384).decode("iso-8859-1")
        blocks=[part for part in raw.replace("\r\n","\n").split("\n\n") if part.startswith("HTTP/")]
        fields=blocks[-1].splitlines()
        status=int(fields[0].split()[1]);headers={}
        for line in fields[1:]:
            key,sep,value=line.partition(":")
            if sep:headers.setdefault(key.strip().lower(),value.strip())
        methods={x.strip().upper() for x in headers.get("allow","").split(",")}
        return {"status":status,"allow_get":"GET" in methods,"allow_post":"POST" in methods,
            "request_id_present":"x-request-id" in headers,
            "json_content":"application/json" in headers.get("content-type",""),
            "redirect":300<=status<400 or "location" in headers}
    except (OSError,ValueError,IndexError,subprocess.SubprocessError):return None
def served_route(stable):
    project=stable["project"];ids={}
    for service in SERVICES:
        rows=containers_for(project,service)
        if len(rows)!=1:raise ValueError("active service")
        ids[service]=rows[0]
    expected={"backend":"efhc-backend:","frontend":"efhc-frontend:"}
    identity={service:cmd(["/usr/bin/docker","inspect","--format","{{.Config.Image}}",ids[service]])
        .decode("ascii").strip()==prefix+C["source_sha"] for service,prefix in expected.items()}
    raw=cmd(["/usr/bin/docker","exec",ids["proxy"],"sh","-c",
        'printf "%s\\n%s\\n" "$APP_DOMAIN" "$API_DOMAIN"'],limit=512)
    domains=raw.decode("ascii").splitlines()
    if len(domains)!=2 or any(not re.fullmatch(r"[A-Za-z0-9.-]{1,253}",v) for v in domains):
        raise ValueError("host identity")
    app,api=domains
    config=cmd(["/usr/bin/docker","exec",ids["proxy"],"cat","/etc/caddy/Caddyfile"],limit=16384)
    markers=json.loads(cmd(["/usr/bin/docker","exec",ids["frontend"],"node","-e",
        FRONTEND_MARKERS],timeout=10,limit=1024))
    probes={
        "app_page":header_probe(app,"/admin/backup"),
        "app_ticket_head":header_probe(app,"/api/admin/backups/download-ticket"),
        "api_ticket_head":header_probe(api,"/api/admin/backups/download-ticket"),
        "app_export_head":header_probe(app,"/api/admin/backups/export-download"),
        "api_export_head":header_probe(api,"/api/admin/backups/export-download")}
    return {"image_source_match":identity,"proxy_log_directive":bool(re.search(
        rb"(?m)^\s*log\s*(?:\{|$)",config)),"frontend_markers":markers,"head_probes":probes}
def optional(call):
    try:return call()
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):return None
def observe_attempts():
    try:
        _,engine=validate_install();stable=prove_live(engine)
        audit=audit_counts(stable);logs=optional(lambda:log_windows(stable))
        serving=optional(lambda:served_route(stable))
        if prove_live(engine)!=stable:raise ValueError("physical identity")
        return {"status":"READ_OK","observed_at":utcnow().isoformat(),
            "audit":audit,"logs":logs,"served_route":serving}
    except Exception:return {"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}
'''
WINDOWS={"previous_0005","installed_0006","recent_retry"}
SERVICES={"backend","frontend","proxy"}
ROUTES={"admin_access","list","job","job_status","ticket","download"}
METHODS={"GET","HEAD","POST","OPTIONS"}
ERROR_CODES={
    "BACKUP_OWNER_REQUIRED","BACKUP_AUDIT_UNAVAILABLE","BACKUP_BROKER_INVALID",
    "BACKUP_ARTIFACT_INVALID","BACKUP_TICKET_INVALID","BACKUP_NOT_FOUND",
    "BACKUP_NOT_READY","BACKUP_TICKET_ALREADY_REQUESTED","BACKUP_TICKET_CAPACITY",
    "BACKUP_UNAVAILABLE","BACKUP_SOURCE_INVALID",
}
def exact(value,keys):
    if type(value) is not dict or set(value)!=set(keys):raise ValueError("shape")
def count(value,limit=1000000):
    if type(value) is not int or not 0<=value<=limit:raise ValueError("count")
def flag(value):
    if type(value) is not bool:raise ValueError("flag")
def validate(data):
    if data=={"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}:return data
    exact(data,{"status","observed_at","audit","logs","served_route"})
    if data["status"]!="READ_OK":raise ValueError("status")
    health.validate_timestamp(data["observed_at"])
    exact(data["audit"],WINDOWS)
    for row in data["audit"].values():
        exact(row,{"export_count","job_count","export_times"})
        count(row["export_count"]);count(row["job_count"])
        if type(row["export_times"]) is not list or len(row["export_times"])>min(20,row["export_count"]):
            raise ValueError("audit times")
        for stamp in row["export_times"]:health.validate_timestamp(stamp)
    if data["logs"] is not None:
        exact(data["logs"],WINDOWS)
        for group in data["logs"].values():
            exact(group,SERVICES)
            for row in group.values():
                exact(row,{"containers_seen","lines_read","possibly_truncated","unavailable",
                           "requests","unattributed","error_codes"})
                count(row["containers_seen"],8);count(row["lines_read"],6000)
                count(row["unavailable"],3);flag(row["possibly_truncated"])
                for key in ("requests","unattributed","error_codes"):
                    if type(row[key]) is not list or len(row[key])>1000:raise ValueError("rows")
                    for item in row[key]:
                        if key=="error_codes":
                            exact(item,{"code","count"})
                            if item["code"] not in ERROR_CODES:raise ValueError("code")
                        else:
                            exact(item,{"method","status","count"}|({"route"} if key=="requests" else set()))
                            if (item["method"] not in METHODS or type(item["status"]) is not int
                                or not 100<=item["status"]<=599
                                or (key=="requests" and item["route"] not in ROUTES)):
                                raise ValueError("request")
                        count(item["count"],6000)
    if data["served_route"] is not None:
        row=data["served_route"]
        exact(row,{"image_source_match","proxy_log_directive","frontend_markers","head_probes"})
        exact(row["image_source_match"],{"backend","frontend"})
        for value in row["image_source_match"].values():flag(value)
        flag(row["proxy_log_directive"])
        exact(row["frontend_markers"],{"page_bundle_found","origin_guard","scope_guard","native_handoff","catch_message"})
        for value in row["frontend_markers"].values():flag(value)
        exact(row["head_probes"],{"app_page","app_ticket_head","api_ticket_head","app_export_head","api_export_head"})
        for probe in row["head_probes"].values():
            if probe is None:continue
            exact(probe,{"status","allow_get","allow_post","request_id_present","json_content","redirect"})
            if type(probe["status"]) is not int or not 100<=probe["status"]<=599:raise ValueError("status")
            for key in ("allow_get","allow_post","request_id_present","json_content","redirect"):flag(probe[key])
    return data

def remote_program():
    return REMOTE+"\nprint(json.dumps(observe_attempts(),separators=(\",\",\":\")))\n"

def start(control,raw):
    label="BRIDGE_RELEASE_BACKUP_ATTEMPT_DIAGNOSE"
    try:
        c,receipt=series.configured_candidate(raw)
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":False,"RECOVERY":False,
            "PRIOR_VERSION":series.PRIOR["version"],"PRIOR_SOURCE":series.PRIOR["source_sha"],
            "PRIOR_ARTIFACT":series.PRIOR["sfx_sha256"],
            "PRIOR_OPERATION":series.operation_id(series.PRIOR["source_sha"],series.PRIOR["sfx_sha256"]),
            "WORKER_SHA":install.NEW_WORKER_SHA,"TARGET_NUMBERED":True,
            "PREVIOUS":series.PRIOR,"INSTALLED_CONFIRMED_AT":health.INSTALLED_CONFIRMED_AT}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        result=prior.transport_for(control).call(recovery.fixed_command(prefix+remote_program()),b"",180)
        recovery.publish(label,validate(json.loads(result)))
    except Exception:
        recovery.publish(label,{"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"})
