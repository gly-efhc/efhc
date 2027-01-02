"""Exact OWNER-authorized numbered successor installation, no worker migration."""
import json
import re
import threading
import time

from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as legacy
from . import release_series_next as series6
from . import release_series_preflight as preflight6
from . import release_series_install as install6
from . import signed_verify_worker as verifier
from .signed_verify import verified_result

INSTALL_APPROVAL = "Sentinel_dbc10902b2448191bf730f7c1bf6abee"
PRIOR = dict(series6.APPROVED_TARGET)
PRIOR_IDENTITY = PRIOR["version"]+"."+PRIOR["series"]
TARGET_VERSION = "1.0.2"
TARGET_SERIES = "0007"
TARGET_IDENTITY = TARGET_VERSION+"."+TARGET_SERIES
APPROVED_TARGET = {
    "version": "1.0.2",
    "series": "0007",
    "claim": "086a75e5192a2d110d5b7a5e3dc33a292595869b2706e72cf896b0909c48e4a2",
    "signed_sha256": "68ef1d19af900e39415d75e0d6512880ff2b1f5d7c2af4a7c2a968d48f4a87e6",
    "signed_size": 11383721,
    "sfx_sha256": "ed003b584d2df7bbdb36c25c1bff7234add3f8cc927c6606d3fcdbc4f7696b13",
    "sfx_bytes": 11569663,
    "inner_zip_sha256": "db36f4f5ac4689d6024c9c27728888b0993164ebc9c322679ca809a14f9541d9",
    "inner_zip_bytes": 11518108,
    "manifest_sha256": "afc56523b4a11ebc6154ee2b88e55a89f49f8691ee486d2353f56d0aea526878",
    "source_sha": "4e7dad30a0580dea386c31caacb9452c1418da29",
    "source_tree": "3f1809c3d5c5a203780c257ed36643cfeabf8ae4",
    "verifier_blob_sha": "3efefde43ebae5adac61de99e972f02b33504e06",
    "fingerprint": "E736775540D72A4F455D1E57C19722803B9A1687"
}
APPROVED_SIGNATURE = "5f8fd31fbe93202ce774a451948f547735b177c693b6c743bd2d8ff250502a7e"
EXPECTED_WORKER = install6.NEW_WORKER_SHA
operation_id = series6.operation_id

def configured_candidate(raw):
    value=json.loads(raw)
    if type(value) is not dict or set(value)!={"expected","verified"}:
        raise ValueError("candidate envelope")
    c=verifier.config(json.dumps(value["expected"]))
    receipt=value["verified"]
    if ({k:v for k,v in c.items() if k!="expires_at"}!=APPROVED_TARGET
            or not verified_result(receipt,c).startswith("BRIDGE_SIGNED_VERIFY_PASS ")
            or receipt["signature_sha256"]!=APPROVED_SIGNATURE
            or receipt["keyring_sha256"]!=series6.APPROVED_KEYRING
            or prior.KEYRING_SHA!=series6.APPROVED_KEYRING
            or c["fingerprint"]!=prior.FINGERPRINT):
        raise ValueError("candidate pins")
    return c,receipt

def read_result(raw, c, target_id):
    """A numbered success requires full approved numbered identity, never SemVer alone."""
    data = json.loads(raw)
    identity = {"operation_id": operation_id(c["source_sha"], c["sfx_sha256"]),
                "target_id": target_id}
    if type(data) is not dict or any(data.get(k) != v for k, v in identity.items()):
        raise ValueError("operation identity")
    status = data.get("status")
    if status == "NOT_FOUND":
        if data != {**identity, "status": "NOT_FOUND"}:
            raise ValueError("unexpected missing receipt")
        return data
    pinned = {**identity, "action": "update", "release_sha": c["source_sha"],
              "artifact_sha256": c["sfx_sha256"]}
    allowed = set(pinned) | {"status", "observed_release_sha", "observed_version",
                            "observed_release_id", "health_ok", "error_code"}
    if (set(data) - allowed
            or status not in {"PENDING", "RUNNING", "FAILED", "RECONCILE_REQUIRED", "SUCCEEDED"}
            or any(data.get(k) != v for k, v in pinned.items())):
        raise ValueError("operation receipt")
    if "observed_release_sha" in data and not re.fullmatch(r"[0-9a-f]{40}", data["observed_release_sha"]):
        raise ValueError("source metadata")
    if "observed_version" in data and not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){1,2}", data["observed_version"]):
        raise ValueError("version metadata")
    if "observed_release_id" in data and (
            not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}\.0(?!000)[0-9]{3}", data["observed_release_id"])
            or data["observed_release_id"].rsplit(".",1)[0]!=data.get("observed_version")):
        raise ValueError("numbered metadata")
    if "error_code" in data and not re.fullmatch(r"[A-Z_]{1,64}", data["error_code"]):
        raise ValueError("error code")
    if "health_ok" in data and type(data["health_ok"]) is not bool:
        raise ValueError("health proof")
    if status == "SUCCEEDED" and (
            data.get("observed_release_sha") != c["source_sha"]
            or data.get("observed_version") != TARGET_VERSION
            or data.get("observed_release_id") != TARGET_IDENTITY
            or data.get("health_ok") is not True
            or "error_code" in data):
        raise ValueError("unproven numbered success")
    return data


def replace_once(source,before,after):
    if source.count(before)!=1:
        raise ValueError("prior controller contract changed")
    return source.replace(before,after)

# The protected existing worker is the already installed series-aware worker.
# These additions are transmitted only through the existing fixed pinned SSH
# transport, and read only catalog metadata, never row contents.
NUMBERED_COMMON = r'''
def active_is(version,source):
    if (version,source)!=(PREVIOUS["version"],PREVIOUS["source_sha"]):
        raise ValueError("prior identity scope")
    link=release/"current"
    if not link.is_symlink() or link.resolve(strict=True)!=release/"releases"/PREVIOUS_IDENTITY:
        raise ValueError("active identity")
    actual=link.resolve(strict=True)
    if (actual/"VERSION").read_text().strip()!=version:
        raise ValueError("prior version")
    if json.loads((actual/"RELEASE_METADATA.json").read_bytes())!=PREVIOUS_METADATA:
        raise ValueError("prior metadata")
    if (actual/"backend/EFHC_PACKAGE_SERIES").read_text().strip()!=PREVIOUS["series"]:
        raise ValueError("prior series")

def exact_existing_master():
    env=release/"shared/release.env";safe(env)
    if env.stat().st_size>1024*1024:raise ValueError("env bound")
    if not env_proof(env.read_bytes())["ton_master_present"]:
        raise ValueError("existing TON encryption master required")

def schema_probe(stable):
    # Exact schema-only snapshot, excluding solely the approved new table
    # and its identity sequence. PostgreSQL emits a random restrict token;
    # remove just its paired framing, not any catalog declarations.
    def db_command(args,max_bytes,seconds):
        result=subprocess.run(["/usr/bin/docker","exec",stable["db_container"],"sh","-ceu",
            'export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=30000"; exec "$@"',
            "efhc-read",*args],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,check=True,timeout=seconds,env=COMMAND_ENV)
        if not 0<len(result.stdout)<=max_bytes:raise ValueError("schema evidence bound")
        return result.stdout
    sql="""SELECT json_build_object(
        'table_count',(SELECT count(*) FROM information_schema.tables
          WHERE table_schema IN ('efhc_core','efhc_admin') AND table_type='BASE TABLE'
          AND (table_schema,table_name)<>('efhc_core','alembic_version')),
        'alembic',(SELECT json_agg(version_num ORDER BY version_num) FROM efhc_core.alembic_version),
        'queue',CASE WHEN to_regclass('efhc_core.ton_verification_jobs') IS NULL THEN NULL
          ELSE json_build_object(
            'columns',(SELECT count(*) FROM pg_attribute WHERE attrelid=to_regclass('efhc_core.ton_verification_jobs') AND attnum>0 AND NOT attisdropped),
            'checks',(SELECT count(*) FROM pg_constraint WHERE conrelid=to_regclass('efhc_core.ton_verification_jobs') AND contype='c' AND convalidated),
            'indexes',(SELECT count(*) FROM pg_index WHERE indrelid=to_regclass('efhc_core.ton_verification_jobs') AND indisvalid AND indisready),
            'sequence',pg_get_serial_sequence('efhc_core.ton_verification_jobs','id')) END)"""
    result=json.loads(db_command(["psql","-X","-v","ON_ERROR_STOP=1","-Atc",sql],8192,40))
    if (set(result)!={"table_count","alembic","queue"} or result["alembic"]!=["0001"]
            or type(result["table_count"]) is not int or result["table_count"]<1):
        raise ValueError("database schema baseline")
    raw=db_command(["pg_dump","--schema-only","--schema=efhc_core","--schema=efhc_admin",
        "--exclude-table=efhc_core.ton_verification_jobs",
        "--exclude-table=efhc_core.ton_verification_jobs_id_seq"],8*1024*1024,60)
    kept=[];markers=[]
    for line in raw.splitlines(keepends=True):
        match=re.fullmatch(rb"\\(restrict|unrestrict) ([A-Za-z0-9]+)\r?\n",line)
        if match:markers.append(match.groups())
        else:kept.append(line)
    if (len(markers)!=2 or markers[0][0]!=b"restrict" or markers[1][0]!=b"unrestrict"
            or markers[0][1]!=markers[1][1]):
        raise ValueError("unexpected schema dump framing")
    result["other_schema_sha256"]=hashlib.sha256(b"".join(kept)).hexdigest()
    return result

def validate_schema_delta(before,after):
    if (set(before)!={"table_count","alembic","queue","other_schema_sha256"}
            or set(after)!=set(before) or before["queue"] is not None
            or before["alembic"]!=["0001"] or after["alembic"]!=before["alembic"]
            or after["table_count"]!=before["table_count"]+1
            or after["other_schema_sha256"]!=before["other_schema_sha256"]
            or after["queue"]!={"columns":19,"checks":11,"indexes":7,
                "sequence":"efhc_core.ton_verification_jobs_id_seq"}):
        raise ValueError("unapproved database schema change")
'''

# Reuse the exact previous qualified route while explicitly replacing every
# legacy-only identity assumption. The old controller remains unchanged.
READ_ONLY=preflight6.READ_ONLY
READ_ONLY=replace_once(READ_ONLY,
    'or record.get("observed_version")!=PREVIOUS["version"]',
    'or record.get("observed_version")!=PREVIOUS["version"]\n            or record.get("observed_release_id")!=PREVIOUS_IDENTITY')
READ_ONLY=replace_once(READ_ONLY,
    '"observed_version":PREVIOUS["version"],"health_ok":True}',
    '"observed_version":PREVIOUS["version"],"observed_release_id":PREVIOUS_IDENTITY,"health_ok":True}')
READ_ONLY=replace_once(READ_ONLY,
    '("EFHC_Bot_v"+PREVIOUS["version"].replace(".","_")+".zip")',
    '("EFHC_Bot_v"+PREVIOUS_IDENTITY.replace(".","_")+".zip")')
READ_ONLY=replace_once(READ_ONLY,
    'release/"releases"/PREVIOUS["version"]/"scripts/release/efhc-update"',
    'release/"releases"/PREVIOUS_IDENTITY/"scripts/release/efhc-update"')
READ_ONLY=replace_once(READ_ONLY,
    '("VERSION="+PREVIOUS["version"]+" SOURCE="+PREVIOUS["source_sha"])',
    '("VERSION="+PREVIOUS["version"]+" RELEASE_ID="+PREVIOUS_IDENTITY+" SOURCE="+PREVIOUS["source_sha"])')
READ_ONLY=replace_once(READ_ONLY,
    '"COMPATIBLE: "+PREVIOUS["version"]+" -> "',
    '"COMPATIBLE: "+PREVIOUS_IDENTITY+" -> "')
READ_ONLY=replace_once(READ_ONLY,
    '    stable=stable_state()',
    '    stable=stable_state()\n    exact_existing_master()\n    schema_before=schema_probe(stable)\n    if schema_before["queue"] is not None:raise ValueError("queue already exists")')
READ_ONLY=replace_once(READ_ONLY,
    '                if member.name not in wanted:continue',
    '''                if member.name=="SFX_MANIFEST.json":
                    if member.size>16384:raise ValueError("manifest bound")
                    data=stream.extractfile(member).read()
                    if hashlib.sha256(data).hexdigest()!=C["manifest_sha256"]:raise ValueError("manifest pin")
                    manifest=json.loads(data)
                    if (manifest.get("update_policy")!={"database_migration_class":"ADDITIVE_APPROVED_TABLES"}
                            or manifest.get("legacy_predecessor")!=SIGNED_PREDECESSOR
                            or manifest.get("release_sha")!=C["source_sha"] or manifest.get("series")!=C["series"]):
                        raise ValueError("signed migration policy")
                if member.name not in wanted:continue''')
READ_ONLY=replace_once(READ_ONLY,
    'if (stable_state()!=stable or digest(journal)!=journal_sha or digest(worker)!=actual_worker):',
    'if (stable_state()!=stable or schema_probe(stable)!=schema_before\n            or digest(journal)!=journal_sha or digest(worker)!=actual_worker):')
READ_ONLY=replace_once(READ_ONLY,
    '"signed_compatibility":True,"active_identity":PREVIOUS["version"],',
    '"signed_compatibility":True,"active_identity":PREVIOUS_IDENTITY,"schema_before":schema_before,')
FULL_CHECK=READ_ONLY.rsplit("print(json.dumps(verify_prior()",1)[0]

UPDATE_COMMON=install6.UPDATE_COMMON
UPDATE_COMMON=replace_once(UPDATE_COMMON,
    '''    if proof!={"status":"PASS","worker_sha256":NEW_WORKER_SHA,"journal_idle":True,
        "prior_receipt":True,"retained_package":True,"verified_backup":True,
        "signed_compatibility":True,"active_identity":PREVIOUS["version"],
        "target_identity":C["version"]+"."+C["series"]}:
        raise ValueError("series preflight")''',
    '''    baseline=proof.pop("schema_before",None)
    if (proof!={"status":"PASS","worker_sha256":NEW_WORKER_SHA,"journal_idle":True,
        "prior_receipt":True,"retained_package":True,"verified_backup":True,
        "signed_compatibility":True,"active_identity":PREVIOUS_IDENTITY,
        "target_identity":C["version"]+"."+C["series"]}
        or type(baseline) is not dict or baseline.get("queue") is not None):
        raise ValueError("series preflight")
    return baseline''')
UPDATE_COMMON=replace_once(UPDATE_COMMON,
    '    full_preflight()\n    stable=stable_state();safe(inbox,True)',
    '    baseline=full_preflight()\n    stable=stable_state();safe(inbox,True)\n    if schema_probe(stable)!=baseline:raise ValueError("schema changed")')
UPDATE_COMMON=replace_once(UPDATE_COMMON,
    '"source_sha":C["source_sha"],"compatible":True,**stable}',
    '"source_sha":C["source_sha"],"compatible":True,"schema_before":baseline,**stable}')
UPDATE_COMMON=replace_once(UPDATE_COMMON,
    'if stable_state()!=stable:raise ValueError("concurrent runtime change")',
    'if stable_state()!=stable or schema_probe(stable)!=baseline:raise ValueError("concurrent runtime change")')
UPDATE_COMMON=replace_once(UPDATE_COMMON,
    '    # Independently verify a fresh predecessor backup',
    '    after=schema_probe(stable)\n    validate_schema_delta(report["schema_before"],after)\n    # Independently verify a fresh predecessor backup')
UPDATE_COMMON=replace_once(UPDATE_COMMON,
    '"db_unchanged":True,"env_unchanged":True,"prior_verified_backup":True,"runtime_healthy":True}',
    '"db_unchanged":True,"env_unchanged":True,"prior_verified_backup":True,"runtime_healthy":True,\n        "schema_before":report["schema_before"]["table_count"],"schema_after":after["table_count"],\n        "other_schema_unchanged":True,"queue_table_verified":True,"frozen_revision":"0001"}')
START=UPDATE_COMMON+install6.START[len(install6.UPDATE_COMMON):]
POST=UPDATE_COMMON+install6.POST[len(install6.UPDATE_COMMON):]
STATUS=install6.STATUS

def prefix(c,receipt):
    predecessor={"version":PRIOR["version"],"series":PRIOR["series"],
        "source_commit":PRIOR["source_sha"],"zip_sha256":PRIOR["inner_zip_sha256"],
        "manifest_sha256":PRIOR["manifest_sha256"],"signer_fingerprint":prior.FINGERPRINT}
    old=series6.PRIOR
    prior_metadata={"version":PRIOR["version"],"series":PRIOR["series"],"source_commit":PRIOR["source_sha"],
        "legacy_predecessor":{"version":old["version"],"series":old["series"],
            "source_commit":old["source_sha"],"zip_sha256":old["inner_zip_sha256"],
            "manifest_sha256":old["manifest_sha256"],"signer_fingerprint":prior.FINGERPRINT}}
    pins={"C":c,"RECEIPT":receipt,"ADDITIVE":False,"RECOVERY":False,
        "PRIOR_VERSION":PRIOR_IDENTITY,"PRIOR_SOURCE":PRIOR["source_sha"],
        "PRIOR_ARTIFACT":PRIOR["sfx_sha256"],"PRIOR_OPERATION":operation_id(PRIOR["source_sha"],PRIOR["sfx_sha256"]),
        "PREVIOUS":PRIOR,"PREVIOUS_IDENTITY":PRIOR_IDENTITY,"PREVIOUS_METADATA":prior_metadata,
        "SIGNED_PREDECESSOR":predecessor,"PREVIOUS_SIGNATURE":series6.APPROVED_SIGNATURE,
        "PREVIOUS_OP":operation_id(PRIOR["source_sha"],PRIOR["sfx_sha256"]),
        "EXPECTED_OLD_WORKER":EXPECTED_WORKER,"NEW_WORKER_SHA":EXPECTED_WORKER}
    return "".join(k+"="+repr(v)+"\n" for k,v in pins.items())

def call(control,c,receipt,script,timeout):
    return prior.transport_for(control).call(recovery.fixed_command(
        prefix(c,receipt)+legacy.COMMON+NUMBERED_COMMON+FULL_CHECK+script),b"",timeout)

def preflight(control,raw):
    try:
        c,receipt=configured_candidate(raw)
        proof=json.loads(call(control,c,receipt,"print(json.dumps(verify_prior(),separators=(\",\",\":\")))",300))
        baseline=proof.get("schema_before")
        expected={"status":"PASS","worker_sha256":EXPECTED_WORKER,"journal_idle":True,
            "prior_receipt":True,"retained_package":True,"verified_backup":True,
            "signed_compatibility":True,"active_identity":PRIOR_IDENTITY,
            "target_identity":TARGET_IDENTITY,"schema_before":baseline}
        if (proof!=expected or type(baseline) is not dict or baseline.get("queue") is not None
                or baseline.get("alembic")!=["0001"] or type(baseline.get("table_count")) is not int
                or not verifier.HEX64.fullmatch(baseline.get("other_schema_sha256",""))):
            raise ValueError("preflight")
        recovery.publish("BRIDGE_SERIES_0007_PREFLIGHT",proof)
    except Exception:
        print("BRIDGE_SERIES_0007_PREFLIGHT_BLOCKED_NO_MUTATION",flush=True)

def post_proof(proof,c):
    n=proof.get("schema_before")
    expected={"status":"SUCCESS","active_release_id":TARGET_IDENTITY,"active_source":c["source_sha"],
        "db_unchanged":True,"env_unchanged":True,"prior_verified_backup":True,"runtime_healthy":True,
        "schema_before":n,"schema_after":n+1 if type(n) is int else None,
        "other_schema_unchanged":True,"queue_table_verified":True,"frozen_revision":"0001"}
    if type(n) is not int or n<1 or proof!=expected:raise ValueError("post update proof")

def start(control,raw,approval,*,status_only=False):
    try:
        if approval!=INSTALL_APPROVAL:raise ValueError("OWNER installation required")
        c,receipt=configured_candidate(raw)
        result=read_result(call(control,c,receipt,STATUS if status_only else START,360),c,prior.META["target_id"])
        recovery.publish("BRIDGE_SERIES_0007_UPDATE_STATUS",result)
        def watch():
            current=result
            try:
                while current["status"] in {"PENDING","RUNNING"}:
                    time.sleep(15)
                    newer=read_result(call(control,c,receipt,STATUS,60),c,prior.META["target_id"])
                    if newer!=current:
                        recovery.publish("BRIDGE_SERIES_0007_UPDATE_STATUS",newer);current=newer
                if current["status"]=="SUCCEEDED":
                    proof=json.loads(call(control,c,receipt,POST,300))
                    post_proof(proof,c)
                    recovery.publish("BRIDGE_SERIES_0007_UPDATE_POST",proof)
            except Exception:
                print("BRIDGE_SERIES_0007_UPDATE_UNKNOWN_NO_RETRY",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:
        print("BRIDGE_SERIES_0007_UPDATE_UNKNOWN_NO_RETRY",flush=True)
