"""Owner-authorized exact AdsGram CSP frontend overlay; signed release untouched."""
import json
import re
import threading

from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series

APPROVAL = "Sentinel_6bb658bf9b5c8191be773fa7b24ea7bb"
PUBLIC_SHA = "9e9829df20c4d3206b4ffc5e24a5ac2a8617219e"
BEFORE_SHA = "0467fa55a4eddc1bd110e2f2b9adb4ae0ec73261d6abd87cd9b0c89d4e7530f2"
AFTER_SHA = "6348b1df011ba363ec3f665c153bcdf69646f0376d0289561b9b2c6b85055ad6"
CSP_BEFORE = "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'self' https://web.telegram.org https://*.telegram.org; form-action 'self'; img-src 'self' data: blob: https:; font-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://telegram.org; connect-src 'self' https: wss:; frame-src 'self' https:; upgrade-insecure-requests"
CSP_AFTER = "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'self' https://web.telegram.org https://*.telegram.org; form-action 'self'; img-src 'self' data: blob: https:; font-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://telegram.org https://sad.adsgram.ai; connect-src 'self' https: wss:; frame-src 'self' https:; upgrade-insecure-requests"
SOURCE_BLOBS = {
    "frontend/next.config.js":"7d33a380a1a9e3f0d1cf6840d37ff562e75ce271",
    "Dockerfile.frontend":"07831c940034981214cc2bc66bcd41f923625da5",
    "docker-compose.yml":"31cd13366c2b2c6bfa3ac49a7458866f0b9e8c3f",
    "scripts/release/release_package.py":"f2b54c7a8b97f0490fe4b283fe252ef1edd4b78b",
}

def authorized_test(raw):
    expected={"public_sha":PUBLIC_SHA,"pages_build_sha":PUBLIC_SHA,
        "native_pass":True,"test_publication_verified":True}
    if json.loads(raw)!=expected:
        raise ValueError("qualified TEST required")

REMOTE = r'''
import fcntl,tempfile,time,shutil
def blob(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
        raise ValueError("source file ownership")
    raw=path.read_bytes()
    return hashlib.sha1(("blob "+str(len(raw))).encode()+b"\0"+raw).hexdigest()

def bounded(args,*,seconds=30,maxbytes=2*1024*1024,environment=None,allow_fail=False):
    result=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,env=environment or COMMAND_ENV,
        timeout=seconds,check=False)
    if len(result.stdout)>maxbytes or (result.returncode and not allow_fail):
        raise ValueError("command")
    return result

def docker(*args,**kwargs):
    return bounded(["/usr/bin/docker",*args],**kwargs)

def image_id(name):
    value=docker("image","inspect","--format","{{.Id}}",name).stdout.decode("ascii").strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}",value):raise ValueError("image identity")
    return value

def image_optional(name):
    result=docker("image","inspect","--format","{{.Id}}",name,allow_fail=True)
    if result.returncode:return None
    value=result.stdout.decode("ascii").strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}",value):raise ValueError("image identity")
    return value

def base_layers(name):
    layers=json.loads(docker("image","inspect","--format","{{json .RootFS.Layers}}",name).stdout)
    if not isinstance(layers,list) or not layers or any(not re.fullmatch(r"sha256:[0-9a-f]{64}",v) for v in layers):
        raise ValueError("base layers")
    return layers

def layout():
    active_link=release/"current"
    active=release/"releases"/IDENTITY
    if not active_link.is_symlink() or active_link.resolve(strict=True)!=active:
        raise ValueError("active release")
    meta=json.loads((active/"RELEASE_METADATA.json").read_bytes())
    if (meta.get("source_commit")!=C["source_sha"] or meta.get("version")!=C["version"]
            or meta.get("series")!=C["series"] or (active/"VERSION").read_text().strip()!=C["version"]):
        raise ValueError("active signed identity")
    for path,expected in SOURCE_BLOBS.items():
        if blob(active/path)!=expected:raise ValueError("signed source changed")
    env=release/"shared/release.env";safe(env)
    project_path=release/"shared/compose-project";safe(project_path)
    project=project_path.read_text("ascii").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}",project):raise ValueError("compose project")
    return active,env,project

def containers(project):
    values={}
    for service in ("db","backend","scheduler","frontend","proxy"):
        raw=docker("ps","--filter","label=com.docker.compose.project="+project,
            "--filter","label=com.docker.compose.service="+service,"--format","{{.ID}}").stdout.decode("ascii").splitlines()
        if len(raw)!=1 or not re.fullmatch(r"[a-f0-9]{12,64}",raw[0]):raise ValueError("runtime service")
        entry=json.loads(docker("inspect","--format","{{json .State}}",raw[0]).stdout)
        image=docker("inspect","--format","{{.Image}}",raw[0]).stdout.decode("ascii").strip()
        if (entry.get("Running") is not True or (entry.get("Health") or {}).get("Status")!="healthy"
                or not re.fullmatch(r"sha256:[0-9a-f]{64}",image)):
            raise ValueError("runtime health")
        values[service]={"id":raw[0],"image":image}
    volumes=docker("volume","ls","--quiet","--filter","label=com.docker.compose.project="+project,
        "--filter","label=com.docker.compose.volume=efhc_postgres_data").stdout.decode("ascii").splitlines()
    if len(volumes)!=1 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",volumes[0]):raise ValueError("database volume")
    return values,volumes[0]

def csp_from_headers(raw):
    rows=raw.decode("iso-8859-1").splitlines()
    statuses=[x.split() for x in rows if x.startswith("HTTP/")]
    values=[x.split(":",1)[1].strip() for x in rows if x.lower().startswith("content-security-policy:")]
    if len(statuses)!=1 or len(statuses[0])<2 or statuses[0][1]!="200" or len(values)!=1:
        raise ValueError("CSP response")
    return values[0]

def live_csp():
    response=bounded(["/usr/bin/curl","--head","--silent","--show-error","--max-time","8",
        "--noproxy","*","--resolve",DOMAIN+":443:127.0.0.1","https://"+DOMAIN+"/"],
        seconds=12,maxbytes=65536)
    return csp_from_headers(response.stdout)

NODE_POLICY=r"""
const fs=require('node:fs');
const expected=process.argv[1];
if(fs.readFileSync('/app/frontend/.efhc-build-id','utf8').trim()!==expected ||
   fs.readFileSync('/app/frontend/.next/BUILD_ID','utf8').trim()!==expected)process.exit(1);
const m=require('/app/frontend/.next/routes-manifest.json');
const found=m.headers.flatMap(r=>r.headers.filter(h=>h.key.toLowerCase()==='content-security-policy').map(h=>h.value));
if(found.length!==1)process.exit(1);
process.stdout.write(found[0]);
"""
def current_compiled(frontend):
    return docker("exec",frontend,"node","-e",NODE_POLICY,C["source_sha"],maxbytes=16384).stdout.decode("ascii")
def candidate_compiled(image):
    return docker("run","--rm","--network","none","--entrypoint","node",image,
        "-e",NODE_POLICY,C["source_sha"],seconds=60,maxbytes=16384).stdout.decode("ascii")

def patch_config(raw):
    if hashlib.sha256(raw).hexdigest()!=BEFORE_SHA or raw.count(b'"https://telegram.org",')!=1:
        raise ValueError("exact config predecessor")
    updated=raw.replace(b'"https://telegram.org",',b'"https://telegram.org https://sad.adsgram.ai",')
    if hashlib.sha256(updated).hexdigest()!=AFTER_SHA:raise ValueError("exact config overlay")
    return updated

def compose_frontend(active,env,project):
    environment=dict(COMMAND_ENV,EFHC_SOURCE_COMMIT=C["source_sha"],APP_VERSION=C["version"],
        EFHC_BACKEND_IMAGE="efhc-backend:"+C["source_sha"],EFHC_FRONTEND_IMAGE="efhc-frontend:"+C["source_sha"])
    docker("compose","--project-name",project,"--project-directory",str(active),
        "--file",str(active/"docker-compose.yml"),"--env-file",str(env),
        "up","-d","--no-deps","--no-build","--force-recreate","frontend",seconds=120,environment=environment)

def wait_runtime(active,env,project,baseline,volume,env_hash,frontend_image,policy):
    end=time.monotonic()+120
    while time.monotonic()<end:
        try:
            values,actual_volume=containers(project)
            if (actual_volume!=volume or digest(env)!=env_hash
                    or any(values[k]!=baseline[k] for k in ("db","backend","scheduler","proxy"))
                    or layout()!=(active,env,project)):
                raise RuntimeError("nonfrontend runtime changed")
            if (values["frontend"]["image"]==frontend_image and
                    current_compiled(values["frontend"]["id"])==policy and live_csp()==policy):
                return values["frontend"]["id"]
        except (ValueError,OSError,subprocess.SubprocessError):
            pass
        time.sleep(3)
    raise ValueError("frontend health/CSP")

RECEIPT_PATH=root/("adsgram-csp-"+C["series"]+"-"+PUBLIC_SHA[:12]+".json")
def journal(data):
    if RECEIPT_PATH.exists():
        safe(RECEIPT_PATH)
        with tempfile.TemporaryDirectory(prefix=".adsgram-marker-",dir=root) as tmp:
            path=Path(tmp)/"next";put(path,pure(data));os.replace(path,RECEIPT_PATH)
    else:put(RECEIPT_PATH,pure(data))
    sync_dir(root)

def diagnose():
    active,env,project=layout();services,volume=containers(project)
    frontend=services["frontend"]
    actual=live_csp();compiled=current_compiled(frontend["id"])
    record=read_metadata(RECEIPT_PATH) if RECEIPT_PATH.exists() else None
    base=image_optional("node:24-slim")
    layers=base_layers(base) if base else []
    directives=[part.strip().split() for part in actual.split(";")]
    allowed=any(row and row[0]=="script-src" and "https://sad.adsgram.ai" in row[1:] for row in directives)
    return {"status":"READ_OK","source":C["source_sha"],"identity":IDENTITY,
        "frontend_image":frontend["image"],"csp_sha256":hashlib.sha256(actual.encode()).hexdigest(),
        "compiled_csp_sha256":hashlib.sha256(compiled.encode()).hexdigest(),
        "compiled_matches_live":compiled==actual,
        "policy_match":"BEFORE" if actual==CSP_BEFORE else "AFTER" if actual==CSP_AFTER else "OTHER",
        "adsgram_allowed":allowed,"base_matches":bool(layers and base_layers(frontend["image"])[:len(layers)]==layers),
        "overlay_status":record.get("status") if record else None}

def apply():
    safe(release/"update.lock");safe(state/"state.json");safe(state/"state.lock");safe(worker)
    with os.fdopen(os.open(release/"update.lock",os.O_RDONLY|os.O_NOFOLLOW),"rb") as guard, \
         os.fdopen(os.open(state/"state.lock",os.O_RDONLY|os.O_NOFOLLOW),"rb") as journal_guard:
        fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        fcntl.flock(journal_guard,fcntl.LOCK_SH|fcntl.LOCK_NB)
        if (digest(worker)!=EXPECTED_WORKER or json.loads((state/"state.json").read_bytes()).get("active") is not None):
            raise ValueError("release worker busy or changed")
        if RECEIPT_PATH.exists():
            raise ValueError("existing patch receipt, reconcile read-only")
        active,env,project=layout();baseline,volume=containers(project);env_hash=digest(env)
        old_image=baseline["frontend"]["image"]
        canonical="efhc-frontend:"+C["source_sha"]
        candidate="efhc-frontend:adsgram-csp-"+PUBLIC_SHA[:12]
        rollback="efhc-frontend:adsgram-pre-"+PUBLIC_SHA[:12]
        if (image_id(canonical)!=old_image or image_optional(candidate) or image_optional(rollback)
                or live_csp()!=CSP_BEFORE or current_compiled(baseline["frontend"]["id"])!=CSP_BEFORE):
            raise ValueError("unqualified predecessor")
        existing_base=base_layers("node:24-slim")
        if base_layers(old_image)[:len(existing_base)]!=existing_base:
            raise ValueError("frontend base image differs")
        package=release/"packages"/("EFHC_Bot_v"+IDENTITY.replace(".","_")+".zip")
        checksum=package.with_suffix(package.suffix+".sha256");safe(package);safe(checksum)
        if (digest(package)!=C["inner_zip_sha256"] or
            checksum.read_bytes()!=(C["inner_zip_sha256"]+"  "+package.name+"\n").encode()):
            raise ValueError("retained signed package")
        record={"status":"PREPARING","source":C["source_sha"],"public_sha":PUBLIC_SHA,
            "old_image":old_image,"old_csp_sha256":hashlib.sha256(CSP_BEFORE.encode()).hexdigest(),
            "patch_sha256":AFTER_SHA}
        journal(record);retagged=False;phase="PACKAGE_VERIFY"
        try:
            with tempfile.TemporaryDirectory(prefix=".adsgram-csp-build-",dir=root) as name:
                staged=Path(name)/"source"
                bounded(["/usr/bin/python3",str(active/"scripts/release/release_package.py"),
                    "verify",str(package),str(checksum),"--extract",str(staged)],seconds=60)
                for path,expected in SOURCE_BLOBS.items():
                    if blob(staged/path)!=expected:raise ValueError("extracted source pin")
                config=staged/"frontend/next.config.js"
                config.write_bytes(patch_config(config.read_bytes()))
                phase="IMAGE_BUILD"
                docker("build","--pull=false","--file",str(staged/"Dockerfile.frontend"),
                    "--build-arg","EFHC_SOURCE_COMMIT="+C["source_sha"],"--tag",candidate,str(staged),
                    seconds=360,maxbytes=8*1024*1024)
            phase="IMAGE_CHECK"
            built=image_id(candidate)
            if (built==old_image or base_layers(built)[:len(existing_base)]!=existing_base
                    or base_layers("node:24-slim")!=existing_base or candidate_compiled(built)!=CSP_AFTER):
                raise ValueError("candidate image CSP/base")
            if containers(project)!=(baseline,volume) or digest(env)!=env_hash or layout()!=(active,env,project):
                raise ValueError("concurrent runtime change")
            record.update(status="BUILT",new_image=built);journal(record)
            phase="ROLLBACK_TAG"
            docker("tag",old_image,rollback)
            if image_id(rollback)!=old_image:raise ValueError("rollback image")
            phase="FRONTEND_ACTIVATION"
            record.update(status="ACTIVATING");journal(record)
            retagged=True  # even an uncertain tag attempt requires rollback/reconciliation
            docker("tag",built,canonical)
            if image_id(canonical)!=built:raise ValueError("candidate tag")
            compose_frontend(active,env,project)
            phase="POST_VERIFY"
            frontend_id=wait_runtime(active,env,project,baseline,volume,env_hash,built,CSP_AFTER)
            record.update(status="SUCCESS",frontend_id=frontend_id,environment_preserved=True,
                nonfrontend_runtime_preserved=True,db_volume_preserved=True,signed_source_preserved=True,
                csp_sha256=hashlib.sha256(CSP_AFTER.encode()).hexdigest())
            journal(record);return record
        except Exception:
            record["failure_stage"]=phase
            if retagged:
                try:
                    docker("tag",old_image,canonical)
                    if image_id(canonical)!=old_image:raise ValueError("rollback tag")
                    compose_frontend(active,env,project)
                    wait_runtime(active,env,project,baseline,volume,env_hash,old_image,CSP_BEFORE)
                    record.update(status="ROLLED_BACK");journal(record);return record
                except Exception:
                    record.update(status="RECONCILE_REQUIRED");journal(record);return record
            record.update(status="FAILED_BEFORE_ACTIVATION");journal(record);return record
'''

def start(control,raw,approval=None,test_proof=None,apply=False):
    try:
        c,_=series.configured_candidate(raw)
        if apply:
            if approval!=APPROVAL:raise ValueError("OWNER approval")
            authorized_test(test_proof)
        pins={"C":c,"IDENTITY":series.TARGET_IDENTITY,"PUBLIC_SHA":PUBLIC_SHA,
            "SOURCE_BLOBS":SOURCE_BLOBS,"BEFORE_SHA":BEFORE_SHA,"AFTER_SHA":AFTER_SHA,
            "EXPECTED_WORKER":series.EXPECTED_WORKER,
            "CSP_BEFORE":CSP_BEFORE,"CSP_AFTER":CSP_AFTER}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        suffix="\nprint(json.dumps("+("apply()" if apply else "diagnose()")+",separators=(\",\",\":\")))\n"
        def watch():
            try:
                value=json.loads(prior.transport_for(control).call(recovery.fixed_command(
                    prefix+recovery.recovery_paths(prior.COMMON)+REMOTE+suffix),b"",900 if apply else 120))
                if value.get("status") not in ({"SUCCESS","ROLLED_BACK","FAILED_BEFORE_ACTIVATION","RECONCILE_REQUIRED"} if apply else {"READ_OK"}):
                    raise ValueError("unexpected result")
                recovery.publish("BRIDGE_ADSGRAM_CSP",value)
            except Exception:
                print("BRIDGE_ADSGRAM_CSP_UNKNOWN_NO_RETRY",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:
        print("BRIDGE_ADSGRAM_CSP_BLOCKED_NO_MUTATION",flush=True)
