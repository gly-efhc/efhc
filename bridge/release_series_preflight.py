"""Pinned read-only preflight for the exact signed 0006 update.

This mode has no submit, update, or protected-worker replacement command.
It performs the signed wrapper check and validates predecessor evidence.
"""
import json
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as legacy
from . import release_series_next as series
from . import signed_verify_worker as verifier

READ_ONLY = r'''
import fcntl
def verify_prior():
    safe(root, True);safe(worker);safe(config);safe(state, True)
    actual_worker = digest(worker)
    if actual_worker != EXPECTED_OLD_WORKER:
        return {"status":"BLOCKED","stage":"WORKER_DIGEST","worker_sha256":actual_worker}
    expected_config = {"target_id": META["target_id"], "state_dir": str(state),
        "inbox_dir": str(inbox), "release_home": str(release),
        "verifier": str(bundle/"sfx_verify.py"), "keyring": str(bundle/"RELEASE-trusted.gpg"),
        "fingerprint": FINGERPRINT, "install_env_file": str(env_file)}
    if read_metadata(config) != expected_config:
        raise ValueError("config")
    # Read the existing journal without reserving or changing an operation.
    journal=state/"state.json";lock=state/"state.lock";safe(journal);safe(lock)
    with os.fdopen(os.open(lock,os.O_RDONLY|os.O_NOFOLLOW),"rb") as guard:
        fcntl.flock(guard,fcntl.LOCK_SH|fcntl.LOCK_NB)
        if journal.stat().st_size>4*1024*1024:raise ValueError("journal size")
        entries=json.loads(journal.read_bytes())
        if entries.get("schema")!=1 or entries.get("active") is not None:
            raise ValueError("journal active")
        record=entries["operations"][PREVIOUS_OP]
        expected_request={"operation_id":PREVIOUS_OP,"target_id":META["target_id"],
            "action":"update","release_sha":PREVIOUS["source_sha"],
            "artifact_sha256":PREVIOUS["sfx_sha256"]}
        if (record.get("request")!=expected_request or record.get("status")!="SUCCEEDED"
            or record.get("observed_release_sha")!=PREVIOUS["source_sha"]
            or record.get("observed_version")!=PREVIOUS["version"]
            or record.get("health_ok") is not True or "error_code" in record):
            raise ValueError("prior journal")
        journal_sha=digest(journal)
    # Existing trusted worker independently checks its exact protected journal
    # when reading the already completed historical operation. No new submit.
    receipt=worker_call({"command":"status","operation_id":PREVIOUS_OP,
        "target_id":META["target_id"]},PREVIOUS_OP)
    expected_receipt={**expected_request,"status":"SUCCEEDED",
        "observed_release_sha":PREVIOUS["source_sha"],
        "observed_version":PREVIOUS["version"],"health_ok":True}
    if receipt!=expected_receipt or digest(journal)!=journal_sha:
        raise ValueError("prior receipt changed")
    active_is(PREVIOUS["version"],PREVIOUS["source_sha"])
    package=release/"packages"/("EFHC_Bot_v"+PREVIOUS["version"].replace(".","_")+".zip")
    checksum=package.with_suffix(package.suffix+".sha256")
    safe(package);safe(checksum)
    if (digest(package)!=PREVIOUS["inner_zip_sha256"]
        or checksum.read_bytes()!=(PREVIOUS["inner_zip_sha256"]+"  "+package.name+"\n").encode()):
        raise ValueError("prior package")
    old_sign=Path("/var/lib/efhc-build-artifacts")/PREVIOUS["claim"]/"signing"
    safe(old_sign,True)
    old_verified=read_metadata(old_sign/"verification.json")
    for key in ("version","series","source_sha","inner_zip_sha256","manifest_sha256",
                "sfx_sha256","signed_sha256"):
        if old_verified.get(key)!=PREVIOUS[key]:raise ValueError("prior signed receipt")
    if (old_verified.get("status")!="SIGNED_CANDIDATE_VERIFIED"
        or old_verified.get("signature_sha256")!=PREVIOUS_SIGNATURE
        or old_verified.get("keyring_sha256")!=KEYRING_SHA
        or old_verified.get("fingerprint")!=FINGERPRINT):
        raise ValueError("prior signature")
    stable=stable_state()
    # Verify an existing full encrypted backup with exact current package,
    # environment and pg_restore list. Only disposable scratch is created.
    verify_fresh_backup(stable,0)
    updater=release/"bin/efhc-update"
    if (not updater.is_symlink() or updater.resolve(strict=True)!=
        release/"releases"/PREVIOUS["version"]/"scripts/release/efhc-update"):
        raise ValueError("updater")
    status=subprocess.run([str(updater),"status"],stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,check=True,timeout=60,env=COMMAND_ENV)
    output=status.stdout.decode("utf-8","strict")
    if len(output)>16384 or ("VERSION="+PREVIOUS["version"]+" SOURCE="+PREVIOUS["source_sha"]) not in output:
        raise ValueError("prior runtime")
    # Signed wrapper performs its own verified previous package/identity
    # check, using disposable extracted files; this is explicitly --check.
    signing=Path("/var/lib/efhc-build-artifacts")/C["claim"]/"signing"
    safe(signing,True);archive=signing/"signed.tar.gz";safe(archive)
    if (archive.stat().st_size!=C["signed_size"] or digest(archive)!=C["signed_sha256"]
        or read_metadata(signing/"verification.json")!=RECEIPT):
        raise ValueError("candidate archive")
    keyring=bundle/"RELEASE-trusted.gpg";safe(keyring)
    if digest(keyring)!=KEYRING_SHA:raise ValueError("keyring")
    name="SFX_EFHC_"+C["series"]+".run";wanted={name,name+".sig",name+".sha256"}
    zip_name="EFHC_Bot_v"+(C["version"]+"."+C["series"]).replace(".","_")+".zip"
    allow=wanted|{zip_name+".sha256","SFX_MANIFEST.json","PACKAGING_EVIDENCE.json",
        "SOURCE_PROVENANCE.json","sfx_verify.py","RELEASE-trusted.gpg",
        "RELEASE-fingerprint.txt","SIGNING_EVIDENCE.json"}
    with tempfile.TemporaryDirectory(prefix=".series-check-",dir=root) as scratch:
        folder=Path(scratch);seen=set()
        with tarfile.open(archive,"r|gz") as stream:
            for member in stream:
                if (member.name not in allow or member.name in seen or not member.isfile()
                    or not 0<member.size<=128*1024*1024):
                    raise ValueError("candidate member")
                seen.add(member.name)
                if member.name not in wanted:continue
                if member.size>(C["sfx_bytes"] if member.name==name else 1024*1024):
                    raise ValueError("candidate bound")
                source=stream.extractfile(member)
                if source is None:raise ValueError("candidate member")
                with os.fdopen(os.open(folder/member.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"wb") as out:
                    shutil.copyfileobj(source,out,65536)
        if seen!=allow:raise ValueError("candidate inventory")
        check_files(folder)
        result=subprocess.run([str(updater),"check","--from",str(folder/name),
            "--checksum",str(folder/(name+".sha256")),"--signature",str(folder/(name+".sig")),
            "--keyring",str(keyring),"--fingerprint",FINGERPRINT],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            check=True,timeout=120,env=COMMAND_ENV)
        if ("COMPATIBLE: "+PREVIOUS["version"]+" -> "+C["version"]+"."+C["series"]+".") not in result.stdout.decode("utf-8"):
            raise ValueError("compatibility")
    if (stable_state()!=stable or digest(journal)!=journal_sha or digest(worker)!=actual_worker):
        raise ValueError("concurrent change")
    active_is(PREVIOUS["version"],PREVIOUS["source_sha"])
    return {"status":"PASS","worker_sha256":actual_worker,"journal_idle":True,
        "prior_receipt":True,"retained_package":True,"verified_backup":True,
        "signed_compatibility":True,"active_identity":PREVIOUS["version"],
        "target_identity":C["version"]+"."+C["series"]}
print(json.dumps(verify_prior(),separators=(",",":")))
'''


# Same protected worker checks, with no package extraction or backup scan.
WORKER_ONLY = READ_ONLY.split("    active_is(",1)[0] + r'''
    return {"status":"PASS","worker_sha256":actual_worker,
            "journal_idle":True,"prior_receipt":True}
print(json.dumps(verify_prior(),separators=(",",":")))
'''


def prefix(c, receipt):
    pins={"C":c,"RECEIPT":receipt,"ADDITIVE":False,"RECOVERY":False,
          "PRIOR_VERSION":series.PRIOR["version"],"PRIOR_SOURCE":series.PRIOR["source_sha"],
          "PRIOR_ARTIFACT":series.PRIOR["sfx_sha256"],
          "PRIOR_OPERATION":series.operation_id(series.PRIOR["source_sha"],series.PRIOR["sfx_sha256"]),
          "PREVIOUS":series.PRIOR,"PREVIOUS_SIGNATURE":legacy.RECOVERY_SIGNATURE,
          "PREVIOUS_OP":series.operation_id(series.PRIOR["source_sha"],series.PRIOR["sfx_sha256"]),
          "EXPECTED_OLD_WORKER":series.EXPECTED_OLD_WORKER}
    return "".join(k+"="+repr(v)+"\n" for k,v in pins.items())


def start(control, raw, worker_only=False, expected_worker=None):
    try:
        c,receipt=series.configured_candidate(raw)
        expected_worker = expected_worker or series.EXPECTED_OLD_WORKER
        if not verifier.HEX64.fullmatch(expected_worker):raise ValueError("worker digest")
        bound=prefix(c,receipt)+"EXPECTED_OLD_WORKER="+repr(expected_worker)+"\n"
        response=json.loads(prior.transport_for(control).call(
            recovery.fixed_command(bound+legacy.COMMON+(WORKER_ONLY if worker_only else READ_ONLY)),b"",240))
        expected={"status":"PASS","worker_sha256":expected_worker,
            "journal_idle":True,"prior_receipt":True,"retained_package":True,
            "verified_backup":True,"signed_compatibility":True,
            "active_identity":series.PRIOR_IDENTITY,"target_identity":series.TARGET_IDENTITY}
        if worker_only:
            expected={k:expected[k] for k in ("status","worker_sha256","journal_idle","prior_receipt")}
        if response!=expected:
            if (set(response)=={"status","stage","worker_sha256"}
                and response["status"]=="BLOCKED" and response["stage"]=="WORKER_DIGEST"
                and verifier.HEX64.fullmatch(response["worker_sha256"])):
                recovery.publish("BRIDGE_SERIES_PREFLIGHT",response)
                return
            raise ValueError("unexpected preflight")
        recovery.publish("BRIDGE_SERIES_PREFLIGHT",response)
    except Exception:
        print("BRIDGE_SERIES_PREFLIGHT_BLOCKED_NO_MUTATION",flush=True)
