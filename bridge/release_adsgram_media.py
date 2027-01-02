"""Exact frontend-only AdsGram media-policy successor; immutable signed release."""
import json
import threading
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series
from . import release_adsgram_csp_0007 as csp
from . import release_adsgram_sdk_0007 as sdk
from . import release_adsgram_guard_0007 as guard

PUBLIC_HEAD="654f3fbc5a693b824bdfd0a60d7369eb9539d332"
PAGES_SHA=None  # exact published successor, pending native/Pages proof
OWNER_ACCEPTANCE=None  # separate OWNER approval required before build/apply
PRIOR_FRONTEND="sha256:f3fd13d049bc15669f34ecc0c991e583885664a7e93d31596af7ca13da67707f"
PRIOR_BACKEND="sha256:9d1f6955989bde3950c5e07f92ffe97ceb7c1433b28194f0a2af745eef769132"
PRIOR_PWA="eb3e8c00e1eb362b4ff73eb5"
MEDIA_CONFIG_SHA="cf7793cf1c5cf0eaf64388180c3b69536701cb2fce6337eff2b449879a16f70a"
PRODUCER_BEFORE="c2b0c5d5527836c0020b24112c936dc3f779d232d2077ddfa1610a409115003c"
PRODUCER_AFTER="9748559cc8355e72f63a16b35ff32560c961cbcf67762c1973858a7ee773127a"
MEDIA_CSP=csp.CSP_AFTER.replace("img-src 'self' data: blob: https:;","img-src 'self' data: blob: https:; media-src 'self' https: blob:;",1)

def authorize(raw,approval):
    if not PAGES_SHA or not OWNER_ACCEPTANCE or approval!=OWNER_ACCEPTANCE:
        raise ValueError("separate OWNER approval and PUBLIC proof required")
    if json.loads(raw)!={"public_head":PUBLIC_HEAD,"pages_build_sha":PAGES_SHA,
        "native_pass":True,"test_publication_verified":True,"owner_acceptance":OWNER_ACCEPTANCE}:
        raise ValueError("exact accepted TEST proof")

REMOTE=r'''
GUARD_RECEIPT=root/("adsgram-guard-"+C["series"]+"-"+GUARD_HEAD[:12]+".json")
SDK_RECEIPT=root/("adsgram-media-"+C["series"]+"-"+PUBLIC_HEAD[:12]+".json")
ROLLBACK_TAG="efhc-frontend:adsgram-media-pre-"+PUBLIC_HEAD[:12]
CANDIDATE_TAG="efhc-frontend:adsgram-media-"+PUBLIC_HEAD[:12]
BACKEND_CANONICAL="efhc-backend:"+C["source_sha"]
PWA_PATH="frontend/src/components/PwaRuntimeStatus.tsx"
PRODUCER_PATH="frontend/pwa/build-release-pwa.mjs"
OLD_POLICY=CSP_AFTER
OLD_CONFIG_SHA=AFTER_SHA
def git_blob(raw):
    return hashlib.sha1(("blob "+str(len(raw))).encode()+b"\0"+raw).hexdigest()
def exact_replace(raw,old,new):
    if raw.count(old)!=1:raise ValueError("exact source hunk")
    changed=raw.replace(old,new)
    if changed.replace(new,old)!=raw:raise ValueError("source hunk reversibility")
    return changed
def pin_sha(raw,expected):
    if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError("source digest")
def patch_media_config(raw):
    pin_sha(raw,OLD_CONFIG_SHA)
    old=b'          "img-src \'self\' data: blob: https:",\n'
    new=old+b'          "media-src \'self\' https: blob:",\n'
    changed=exact_replace(raw,old,new)
    pin_sha(changed,MEDIA_CONFIG_SHA)
    return changed
def patch_producer(raw):
    pin_sha(raw,PRODUCER_BEFORE)
    changed=exact_replace(raw,b'["package-lock.json","serwist.config.mjs"',
        b'["package-lock.json","next.config.js","serwist.config.mjs"')
    pin_sha(changed,PRODUCER_AFTER)
    return changed
def patch_frontend(extracted):
    for relative,expected in OLD_BLOBS.items():
        path=extracted/relative
        if blob(path)!=expected:raise ValueError("signed source predecessor")
        if relative==PWA_PATH:
            raw=exact_replace(path.read_bytes(),b"getPwaPublicCacheRevision, isPwaMaintenancePending, requestPwaUpdate",
                b"getPwaPublicCacheRevision, isPwaAdActive, isPwaMaintenancePending, requestPwaUpdate")
            raw=exact_replace(raw,b"const safeForMaintenance = () => !disposed &&",b"const safeForMaintenance = () => !disposed && !isPwaAdActive() &&")
        else:
            raw=PATCHES[relative].encode("utf8")
            if git_blob(raw)!=NEW_BLOBS[relative]:raise ValueError("qualified source blob")
        path.write_bytes(raw)
    config=extracted/"frontend/next.config.js"
    config.write_bytes(patch_media_config(patch_config(config.read_bytes())))
    producer=extracted/PRODUCER_PATH
    producer.write_bytes(patch_producer(producer.read_bytes()))
    if blob(extracted/"frontend/package-lock.json")!=LOCK_BLOB or blob(extracted/"frontend/package.json")!=PACKAGE_BLOB:
        raise ValueError("unchanged package dependencies")
def media_predecessor():
    active,env,project=layout();baseline,volume=containers(project)
    safe(GUARD_RECEIPT);record=read_metadata(GUARD_RECEIPT)
    if (record.get("status")!="SUCCESS" or record.get("source")!=C["source_sha"]
        or record.get("public_head")!=GUARD_HEAD or record.get("candidate_frontend")!=PRIOR_IMAGE
        or record.get("candidate_backend")!=PRIOR_BACKEND or record.get("new_pwa")!=PRIOR_PWA
        or baseline["frontend"]["image"]!=PRIOR_IMAGE or image_id(CANONICAL_TAG)!=PRIOR_IMAGE
        or baseline["backend"]["image"]!=PRIOR_BACKEND or image_id(BACKEND_CANONICAL)!=PRIOR_BACKEND
        or baseline["scheduler"]["image"]!=SCHEDULER_IMAGE or live_csp()!=OLD_POLICY
        or current_compiled(baseline["frontend"]["id"])!=OLD_POLICY
        or compose_config_status(active,env,project,legacy=False)!="OK"):
        raise ValueError("exact current guard runtime")
    package=release/"packages"/("EFHC_Bot_v"+IDENTITY.replace(".","_")+".zip")
    checksum=package.with_suffix(package.suffix+".sha256");safe(package);safe(checksum)
    if digest(package)!=C["inner_zip_sha256"] or checksum.read_bytes()!=(C["inner_zip_sha256"]+"  "+package.name+"\n").encode():
        raise ValueError("retained signed package")
    previous=inspect_sdk_image(PRIOR_IMAGE)
    if previous["pwa"]!=PRIOR_PWA or previous["manifest_sha256"]!=record.get("manifest_sha256") or previous["sw_sha256"]!=record.get("sw_sha256"):
        raise ValueError("exact guard generation")
    return active,env,project,baseline,volume,package,checksum,previous
@contextlib.contextmanager
def new_policy():
    global CSP_AFTER,AFTER_SHA
    CSP_AFTER,AFTER_SHA=MEDIA_CSP,MEDIA_CONFIG_SHA
    try:yield
    finally:CSP_AFTER,AFTER_SHA=OLD_POLICY,OLD_CONFIG_SHA
def media_build():
    with sdk_lock():
        active,env,project,baseline,volume,package,checksum,previous=media_predecessor()
        if SDK_RECEIPT.exists() or any(image_optional(tag) for tag in (ROLLBACK_TAG,CANDIDATE_TAG)):
            raise ValueError("build precondition, no replay")
        env_hash=digest(env)
        record={"status":"BUILDING","source":C["source_sha"],"public_head":PUBLIC_HEAD,"pages_sha":PAGES_SHA,
            "prior_image":PRIOR_IMAGE,"prior_pwa":PRIOR_PWA,"media_config_sha256":MEDIA_CONFIG_SHA,
            "pwa_producer_sha256":PRODUCER_AFTER}
        sdk_journal(record);phase="SOURCE_VERIFY"
        try:
            with tempfile.TemporaryDirectory(prefix=".ads-media-build-",dir=root) as name:
                stage=Path(name);extracted=stage/"signed";context=stage/"front";context.mkdir()
                if bounded(["/usr/bin/python3",str(active/"scripts/release/release_package.py"),
                    "verify",str(package),str(checksum),"--extract",str(extracted)],seconds=90).stdout.decode("ascii").strip()!=C["source_sha"]:
                    raise ValueError("signed package source")
                patch_frontend(extracted)
                os.rename(extracted/"frontend",context/"frontend")
                (context/"Dockerfile").write_bytes(sdk_recipe())
                docker("tag",PRIOR_IMAGE,ROLLBACK_TAG)
                if image_id(ROLLBACK_TAG)!=PRIOR_IMAGE:raise ValueError("rollback tag")
                phase="FRONTEND_BUILD"
                docker("build","--pull=false","--file",str(context/"Dockerfile"),"--build-arg","EFHC_SOURCE_COMMIT="+C["source_sha"],
                    "--tag",CANDIDATE_TAG,str(context),seconds=660,maxbytes=8*1024*1024)
            phase="QUALIFY_FRONTEND"
            built=image_id(CANDIDATE_TAG)
            with new_policy():
                info=verify_derived(built,previous)
                verify_new_runtime(built)
            if containers(project)!=(baseline,volume) or digest(env)!=env_hash or layout()!=(active,env,project):
                raise ValueError("runtime changed")
            record.update(status="READY",candidate_image=built,new_pwa=info["pwa"],
                new_manifest_sha256=info["manifest_sha256"],new_sw_sha256=info["sw_sha256"],
                node=info["node"],verified_files=info["files"],image_verified=True,isolated_runtime_pass=True)
        except Exception:record.update(status="BUILD_FAILED",failure_stage=phase)
        sdk_journal(record);return record
def media_apply():
    with sdk_lock():
        active,env,project,baseline,volume,package,checksum,previous=media_predecessor()
        safe(SDK_RECEIPT);record=read_metadata(SDK_RECEIPT)
        if (record.get("status")!="READY" or record.get("source")!=C["source_sha"] or record.get("public_head")!=PUBLIC_HEAD
            or record.get("pages_sha")!=PAGES_SHA or record.get("prior_image")!=PRIOR_IMAGE
            or record.get("media_config_sha256")!=MEDIA_CONFIG_SHA or record.get("pwa_producer_sha256")!=PRODUCER_AFTER
            or record.get("image_verified") is not True or record.get("isolated_runtime_pass") is not True
            or image_id(ROLLBACK_TAG)!=PRIOR_IMAGE or image_id(CANDIDATE_TAG)!=record.get("candidate_image")):
            raise ValueError("qualified candidate receipt")
        built=image_id(CANDIDATE_TAG)
        with new_policy():info=verify_derived(built,previous)
        if (info["pwa"]!=record.get("new_pwa") or info["sw_sha256"]!=record.get("new_sw_sha256")
            or info["manifest_sha256"]!=record.get("new_manifest_sha256")):
            raise ValueError("qualified image changed")
        env_hash=digest(env);record.update(status="ACTIVATING");sdk_journal(record);phase="FRONTEND_ACTIVATION"
        try:
            docker("tag",built,CANONICAL_TAG)
            if image_id(CANONICAL_TAG)!=built:raise ValueError("candidate tag")
            compose_frontend(active,env,project);phase="POST_VERIFY"
            cid=wait_runtime(active,env,project,baseline,volume,env_hash,built,MEDIA_CSP)
            value=docker("exec",cid,"node","-e",NODE_VERIFY,C["source_sha"],seconds=120,maxbytes=4096).stdout
            if json.loads(value)!=info:raise ValueError("active PWA inventory")
            raw=bounded(["/usr/bin/curl","--silent","--show-error","--fail","--max-time","8","--noproxy","*",
                "--resolve",DOMAIN+":443:127.0.0.1","https://"+DOMAIN+"/pwa-build.json"],seconds=12,maxbytes=2*1024*1024).stdout
            if hashlib.sha256(raw).hexdigest()!=info["manifest_sha256"]:raise ValueError("live PWA manifest")
            record.update(status="SUCCESS",environment_preserved=True,db_volume_preserved=True,
                nonfrontend_runtime_preserved=True,signed_source_preserved=True,frontend_id=cid)
        except Exception:
            record["failure_stage"]=phase
            try:
                docker("tag",PRIOR_IMAGE,CANONICAL_TAG)
                if image_id(CANONICAL_TAG)!=PRIOR_IMAGE:raise ValueError("rollback tag")
                compose_frontend(active,env,project)
                wait_runtime(active,env,project,baseline,volume,env_hash,PRIOR_IMAGE,OLD_POLICY)
                record.update(status="ROLLED_BACK")
            except Exception:record.update(status="RECONCILE_REQUIRED")
        sdk_journal(record);return record
def media_status():
    if not SDK_RECEIPT.exists():return {"status":"NOT_STARTED"}
    safe(SDK_RECEIPT);return read_metadata(SDK_RECEIPT)
'''
def start(control,raw,approval=None,test_proof=None,mode="status"):
    try:
        c,_=series.configured_candidate(raw)
        if mode not in {"build","apply","status"}:raise ValueError("mode")
        if mode in {"build","apply"}:authorize(test_proof,approval)
        frontend=lambda values:{k:v for k,v in values.items() if k.startswith("frontend/")}
        pins={"C":c,"IDENTITY":series.TARGET_IDENTITY,"PUBLIC_SHA":csp.PUBLIC_SHA,
            "SOURCE_BLOBS":csp.SOURCE_BLOBS,"BEFORE_SHA":csp.BEFORE_SHA,"AFTER_SHA":csp.AFTER_SHA,
            "EXPECTED_WORKER":series.EXPECTED_WORKER,"APPROVED_OLD_IMAGE":csp.APPROVED_OLD_IMAGE,
            "CSP_BEFORE":csp.CSP_BEFORE,"CSP_AFTER":csp.CSP_AFTER,"PUBLIC_HEAD":PUBLIC_HEAD,"PAGES_SHA":PAGES_SHA,
            "PATCHES":frontend(guard.PATCHES),"OLD_BLOBS":frontend(guard.OLD_BLOBS),"NEW_BLOBS":frontend(guard.NEW_BLOBS),
            "LOCK_BLOB":sdk.LOCK_BLOB,"PACKAGE_BLOB":sdk.PACKAGE_BLOB,
            "PRIOR_IMAGE":PRIOR_FRONTEND,"PRIOR_BACKEND":PRIOR_BACKEND,"PRIOR_PWA":PRIOR_PWA,
            "SCHEDULER_IMAGE":guard.BACKEND_IMAGE,"GUARD_HEAD":guard.PUBLIC_HEAD,"MEDIA_CSP":MEDIA_CSP,
            "MEDIA_CONFIG_SHA":MEDIA_CONFIG_SHA,"PRODUCER_BEFORE":PRODUCER_BEFORE,"PRODUCER_AFTER":PRODUCER_AFTER}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        def watch():
            try:
                script=prefix+recovery.recovery_paths(prior.COMMON)+csp.REMOTE+sdk.REMOTE+REMOTE+"\nprint(json.dumps(media_"+mode+"(),separators=(\",\",\":\")))\n"
                command=recovery.fixed_command(script)
                if len(command.encode("utf8"))>120000:raise ValueError("command bound")
                value=json.loads(prior.transport_for(control).call(command,b"",1100 if mode=="build" else 500 if mode=="apply" else 120))
                recovery.publish("BRIDGE_ADSGRAM_MEDIA",value)
            except Exception:print("BRIDGE_ADSGRAM_MEDIA_UNKNOWN_NO_RETRY",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:print("BRIDGE_ADSGRAM_MEDIA_BLOCKED_NO_MUTATION",flush=True)
