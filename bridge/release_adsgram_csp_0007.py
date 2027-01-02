"""Owner-authorized exact AdsGram CSP frontend overlay; signed release untouched."""
import json
import re
import threading

from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series

APPROVAL = "Sentinel_6bb658bf9b5c8191be773fa7b24ea7bb"
PUBLIC_SHA = "9e9829df20c4d3206b4ffc5e24a5ac2a8617219e"
APPROVED_OLD_IMAGE = "sha256:d6079d71acb4c7953e764dc9f459d18e7b28e54871121753011f6903e9b9f115"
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
import base64,fcntl,tempfile,time,shutil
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

def image_config(name):
    return json.loads(docker("image","inspect","--format","{{json .Config}}",name).stdout)

def patch_manifest(raw):
    if not 0<len(raw)<=2*1024*1024:raise ValueError("routes manifest bound")
    original=json.loads(raw)
    matches=[header for route in original["headers"] for header in route["headers"]
             if header["key"].lower()=="content-security-policy"]
    if len(matches)!=1 or matches[0]["value"]!=CSP_BEFORE:raise ValueError("compiled CSP predecessor")
    before=json.dumps(CSP_BEFORE,ensure_ascii=False).encode("utf8")
    after=json.dumps(CSP_AFTER,ensure_ascii=False).encode("utf8")
    if raw.count(before)!=1:raise ValueError("compiled CSP representation")
    patched=raw.replace(before,after)
    matches[0]["value"]=CSP_AFTER
    if json.loads(patched)!=original:raise ValueError("manifest changed outside CSP")
    return patched

NODE_FILES=r"""
const fs=require('node:fs');
const files=['/app/frontend/next.config.js','/app/frontend/.next/routes-manifest.json'];
const result=files.map(p=>{const st=fs.lstatSync(p);
 if(!st.isFile())process.exit(1);
 const bytes=fs.readFileSync(p);
 if(bytes.length<1||bytes.length>2*1024*1024)process.exit(1);
 return {uid:st.uid,gid:st.gid,mode:st.mode&511,data:bytes.toString('base64')};
});
process.stdout.write(JSON.stringify(result));
"""
def decode_files(raw):
    values=json.loads(raw)
    if type(values) is not list or len(values)!=2:raise ValueError("image file inventory")
    result=[]
    for row in values:
        if (type(row) is not dict or set(row)!={"uid","gid","mode","data"}
                or any(type(row[k]) is not int or not 0<=row[k]<=65535 for k in ("uid","gid"))
                or row["mode"] not in (0o600,0o640,0o644)):
            raise ValueError("image file metadata")
        data=base64.b64decode(row["data"],validate=True)
        if not 0<len(data)<=2*1024*1024:raise ValueError("image file bound")
        result.append((row["uid"],row["gid"],row["mode"],data))
    return result

def read_files_running(container):
    return decode_files(docker("exec",container,"node","-e",NODE_FILES,maxbytes=6*1024*1024).stdout)

def read_files_image(image):
    return decode_files(docker("run","--rm","--network","none","--entrypoint","node",image,
        "-e",NODE_FILES,seconds=60,maxbytes=6*1024*1024).stdout)

def image_overlay_dockerfile(rollback,files):
    if not re.fullmatch(r"efhc-frontend:adsgram-pre-[0-9a-f]{12}",rollback) or len(files)!=2:
        raise ValueError("local base tag")
    lines=["FROM "+rollback]
    for source,dest,metadata in zip(("next.config.js","routes-manifest.json"),
            ("/app/frontend/next.config.js","/app/frontend/.next/routes-manifest.json"),files):
        uid,gid,mode,_=metadata
        lines.append("COPY --chown="+str(uid)+":"+str(gid)+" --chmod="+format(mode,"04o")+" "+source+" "+dest)
    return ("\n".join(lines)+"\n").encode("ascii")


def compose_environment(env,project,*,legacy=False):
    environment=dict(COMMAND_ENV,EFHC_SOURCE_COMMIT=C["source_sha"],APP_VERSION=C["version"],
        EFHC_BACKEND_IMAGE="efhc-backend:"+C["source_sha"],EFHC_FRONTEND_IMAGE="efhc-frontend:"+C["source_sha"])
    if not legacy:
        environment.update(EFHC_ENV_FILE=str(env),COMPOSE_PROJECT_NAME=project)
    return environment

def compose_args(active,env,project):
    return ["compose","--project-name",project,"--project-directory",str(active),
        "--file",str(active/"docker-compose.yml"),"--env-file",str(env)]

def classify_compose_error(returncode,stderr):
    if returncode==0:return "OK"
    if b"EFHC_ENV_FILE" in stderr or b"Set the release environment file" in stderr:
        return "REQUIRED_ENV_FILE_MISSING"
    return "OTHER_CONFIG_ERROR"

def compose_config_status(active,env,project,*,legacy):
    result=subprocess.run(["/usr/bin/docker",*compose_args(active,env,project),"config","--quiet"],
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,
        env=compose_environment(env,project,legacy=legacy),timeout=30,check=False)
    # No interpolated environment, token, stderr or raw config leaves the host.
    return classify_compose_error(result.returncode,result.stderr)

def compose_frontend(active,env,project):
    if compose_config_status(active,env,project,legacy=False)!="OK":
        raise ValueError("compose configuration")
    docker(*compose_args(active,env,project),
        "up","-d","--no-deps","--no-build","--force-recreate","frontend",seconds=120,environment=compose_environment(env,project))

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

def diag_frontend(project):
    ids=docker("ps","-a","--filter","label=com.docker.compose.project="+project,
        "--filter","label=com.docker.compose.service=frontend","--format","{{.ID}}").stdout.decode("ascii").splitlines()
    if len(ids)>4:raise ValueError("unexpected frontend containers")
    results=[]
    for cid in ids:
        if not re.fullmatch(r"[a-f0-9]{12,64}",cid):raise ValueError("container identity")
        entry=json.loads(docker("inspect","--format","{{json .State}}",cid).stdout)
        image=docker("inspect","--format","{{.Image}}",cid).stdout.decode("ascii").strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}",image):raise ValueError("container image")
        status=entry.get("Status")
        health=(entry.get("Health") or {}).get("Status")
        results.append({"id":cid,"image":image,"running":entry.get("Running") is True,
            "status":status if status in ("created","running","paused","restarting","removing","exited","dead") else "unknown",
            "health":health if health in ("healthy","unhealthy","starting") else None})
    return results

def diagnose():
    active,env,project=layout()
    record=read_metadata(RECEIPT_PATH) if RECEIPT_PATH.exists() else None
    frontend_rows=diag_frontend(project)
    canonical=image_optional("efhc-frontend:"+C["source_sha"])
    candidate=image_optional("efhc-frontend:adsgram-csp-"+PUBLIC_SHA[:12])
    rollback=image_optional("efhc-frontend:adsgram-pre-"+PUBLIC_SHA[:12])
    result={"status":"READ_OK","source":C["source_sha"],"identity":IDENTITY,
        "frontend_containers":frontend_rows,"canonical_image":canonical,
        "candidate_image":candidate,"rollback_image":rollback,
        "legacy_compose_config":compose_config_status(active,env,project,legacy=True),
        "corrected_compose_config":compose_config_status(active,env,project,legacy=False),
        "overlay_status":record.get("status") if record else None,
        "failure_stage":record.get("failure_stage") if record else None,
        "receipt_old_image":record.get("old_image") if record else None,
        "receipt_new_image":record.get("new_image") if record else None}
    try:
        services,volume=containers(project)
        frontend=services["frontend"]
        actual=live_csp();compiled=current_compiled(frontend["id"])
        base=image_optional("node:24-slim")
        layers=base_layers(base) if base else []
        directives=[part.strip().split() for part in actual.split(";")]
        allowed=any(row and row[0]=="script-src" and "https://sad.adsgram.ai" in row[1:] for row in directives)
        result.update(all_services_healthy=True,frontend_image=frontend["image"],
            csp_sha256=hashlib.sha256(actual.encode()).hexdigest(),
            compiled_csp_sha256=hashlib.sha256(compiled.encode()).hexdigest(),
            compiled_matches_live=compiled==actual,
            policy_match="BEFORE" if actual==CSP_BEFORE else "AFTER" if actual==CSP_AFTER else "OTHER",
            adsgram_allowed=allowed,base_matches=bool(layers and base_layers(frontend["image"])[:len(layers)]==layers),
            direct_image_matches=frontend["image"]==APPROVED_OLD_IMAGE)
    except (ValueError,OSError,subprocess.SubprocessError):
        result.update(all_services_healthy=False)
    return result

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
        if (old_image!=APPROVED_OLD_IMAGE or image_id(canonical)!=old_image or image_optional(candidate) or image_optional(rollback)
                or live_csp()!=CSP_BEFORE or current_compiled(baseline["frontend"]["id"])!=CSP_BEFORE):
            raise ValueError("unqualified predecessor")
        existing_layers=base_layers(old_image)
        existing_config=image_config(old_image)
        old_files=read_files_running(baseline["frontend"]["id"])
        if old_files!=read_files_image(old_image):raise ValueError("running image differs from immutable image")
        patched_files=[
            (*old_files[0][:3],patch_config(old_files[0][3])),
            (*old_files[1][:3],patch_manifest(old_files[1][3])),
        ]
        package=release/"packages"/("EFHC_Bot_v"+IDENTITY.replace(".","_")+".zip")
        checksum=package.with_suffix(package.suffix+".sha256");safe(package);safe(checksum)
        if (digest(package)!=C["inner_zip_sha256"] or
            checksum.read_bytes()!=(C["inner_zip_sha256"]+"  "+package.name+"\n").encode()):
            raise ValueError("retained signed package")
        record={"status":"PREPARING","source":C["source_sha"],"public_sha":PUBLIC_SHA,
            "old_image":old_image,"old_csp_sha256":hashlib.sha256(CSP_BEFORE.encode()).hexdigest(),
            "patch_sha256":AFTER_SHA,"old_manifest_sha256":hashlib.sha256(old_files[1][3]).hexdigest(),
            "new_manifest_sha256":hashlib.sha256(patched_files[1][3]).hexdigest()}
        journal(record);retagged=False;phase="LOCAL_BASE_TAG"
        try:
            docker("tag",old_image,rollback)
            if image_id(rollback)!=old_image:raise ValueError("rollback image")
            phase="IMAGE_BUILD"
            with tempfile.TemporaryDirectory(prefix=".adsgram-csp-derived-",dir=root) as name:
                staged=Path(name)
                for filename,metadata in zip(("next.config.js","routes-manifest.json"),patched_files):
                    (staged/filename).write_bytes(metadata[3])
                (staged/"Dockerfile").write_bytes(image_overlay_dockerfile(rollback,patched_files))
                docker("build","--pull=false","--network=none","--file",str(staged/"Dockerfile"),
                    "--tag",candidate,str(staged),seconds=180,maxbytes=2*1024*1024)
            phase="IMAGE_CHECK"
            built=image_id(candidate)
            layers=base_layers(built)
            if (built==old_image or image_id(rollback)!=old_image
                    or layers[:len(existing_layers)]!=existing_layers or len(layers)!=len(existing_layers)+2
                    or image_config(built)!=existing_config or read_files_image(built)!=patched_files
                    or candidate_compiled(built)!=CSP_AFTER):
                raise ValueError("candidate derived image CSP/layers/config")
            if containers(project)!=(baseline,volume) or digest(env)!=env_hash or layout()!=(active,env,project):
                raise ValueError("concurrent runtime change")
            record.update(status="BUILT",new_image=built,old_layers_preserved=True,
                image_config_unchanged=True,exact_two_file_delta=True);journal(record)
            phase="FRONTEND_ACTIVATION"
            record.update(status="ACTIVATING");journal(record)
            retagged=True  # even an uncertain tag attempt requires rollback/reconciliation
            docker("tag",built,canonical)
            if image_id(canonical)!=built:raise ValueError("candidate tag")
            compose_frontend(active,env,project)
            phase="POST_VERIFY"
            frontend_id=wait_runtime(active,env,project,baseline,volume,env_hash,built,CSP_AFTER)
            if read_files_running(frontend_id)!=patched_files:raise ValueError("running frontend overlay files")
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
            "EXPECTED_WORKER":series.EXPECTED_WORKER,"APPROVED_OLD_IMAGE":APPROVED_OLD_IMAGE,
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
