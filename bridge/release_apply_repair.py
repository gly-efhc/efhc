"""Targeted generated DSN correction after proven pre-application failure."""
import json
import re
from .release_apply import fixed_command, transport_for, OPERATION
from .release_apply_diagnose import DIAGNOSE

# Reuse only verified extraction and local redacted diagnostic helpers.
REPAIR = DIAGNOSE.split("\ndef diagnose():", 1)[0] + r"""
from urllib.parse import quote, unquote, urlsplit
KEYS={"POSTGRES_DB","POSTGRES_USER","POSTGRES_PASSWORD","DATABASE_URL","SYNC_DATABASE_URL"}
DSNS={"DATABASE_URL":"postgresql+asyncpg","SYNC_DATABASE_URL":"postgresql"}
repair_marker=root/"db-dsn-repair.json"
def parse_literal(value):
    value=value.strip()
    if value.startswith("'") and value.endswith("'"):
        value=value[1:-1]
    if not re.fullmatch(r"[A-Za-z0-9_+:/@.%\-]*",value):
        raise ValueError("unsupported DB literal")
    return value
def db_values(data):
    result={}
    positions={}
    lines=data.splitlines(keepends=True)
    for index,line in enumerate(lines):
        match=re.match(rb"^([A-Z_]+)=(.*?)(\r?\n)?$",line)
        if not match: continue
        name=match.group(1).decode("ascii")
        if name not in KEYS: continue
        if name in result: raise ValueError("duplicate DB variable")
        result[name]=parse_literal(match.group(2).decode("ascii"))
        positions[name]=index
    if set(result)!=KEYS: raise ValueError("missing DB variable")
    return result,positions,lines
def dsn_matches(value,scheme,db,user,password):
    u=urlsplit(value)
    return (u.scheme==scheme and u.hostname=="db" and u.port==5432
            and unquote(u.username or "")==user and unquote(u.path)=="/"+db
            and not u.query and not u.fragment
            and u.password is not None and unquote(u.password)==password)
def canonical_config(extracted,candidate):
    scripts=extracted/"scripts/release"
    rc,out=call(["/usr/bin/python3","-B","-s",str(scripts/"deployment_preflight.py"),
                 "--profile",str(candidate)],30)
    if rc or out.strip()!="production": return False
    script=('set -euo pipefail; source "$1/runtime.sh"; root="$2"; cd "$root"; '
            'export EFHC_ENV_FILE="$3"; release_config "$4"')
    rc,_=call(["/bin/bash","-c",script,"efhc-guard",str(scripts),
               str(extracted),str(candidate),SOURCE],60)
    return rc==0
def repair():
    safe(root,True)
    safe(root/"state/claim",True)
    if read_metadata(root/"state/claim/state.json")!={**META,"operation_id":OPERATION,"status":"PREPARED"}:
        return {"status":"CLAIM_MISMATCH"}
    previous=fixed_worker(STATUS)
    if previous.get("status")!="RECONCILE_REQUIRED" or previous.get("error_code")!="MUTATION_UNCERTAIN":
        return {"status":"FAILED_ATTEMPT_MISMATCH"}
    for path in (release/"current",release/"shared/release.env",
                 release/"shared/compose-project",release/"update.state"):
        if os.path.lexists(path): return {"status":"APPLICATION_STATE_PRESENT"}
    for directory in (release/"releases",release/"packages"):
        if any(directory.iterdir()): return {"status":"APPLICATION_DATA_PRESENT"}
    safe(release/"shared/backup.key")
    for cmd in (["/usr/bin/docker","ps","-a","--filter","name=efhc","--format","{{.ID}}"],
                ["/usr/bin/docker","volume","ls","--filter","name=efhc","--format","{{.Name}}"]):
        rc,out=call(cmd,20)
        if rc or out.strip(): return {"status":"RUNTIME_STATE_PRESENT"}
    safe(env_file)
    if stat.S_IMODE(env_file.lstat().st_mode)!=0o600 or env_file.stat().st_size>1048576:
        return {"status":"ENV_UNSAFE"}
    if os.path.lexists(repair_marker):
        return read_metadata(repair_marker)
    # Exact independent signed verifier + package metadata pins.
    run,checksum,signature,keyring,verifier=verify_inputs()
    with tempfile.TemporaryDirectory(prefix="db-repair-",dir=root/"work") as temporary:
        work=Path(temporary)
        with open(os.devnull,"w") as quiet:
            with contextlib.redirect_stdout(quiet),contextlib.redirect_stderr(quiet):
                candidate=verifier.authenticate(work,run,checksum,signature,keyring,FINGERPRINT)
        stage=work/"stage"; extracted=work/"release"
        rc,_=call(["/bin/bash",str(candidate),"--noexec","--target",str(stage)])
        if rc: return {"status":"SIGNED_EXTRACT_FAILED"}
        packages=list(stage.glob("EFHC_Bot_v*.zip"))
        if len(packages)!=1: return {"status":"SIGNED_LAYOUT_FAILED"}
        package=packages[0]
        rc,_=call(["/usr/bin/python3","-B","-s",str(stage/"release_package.py"),
                   "verify",str(package),str(package)+".sha256","--extract",str(extracted)])
        if rc: return {"status":"SIGNED_PACKAGE_FAILED"}
        if json.loads((extracted/"RELEASE_METADATA.json").read_bytes()).get("source_commit")!=SOURCE:
            return {"status":"SIGNED_SOURCE_MISMATCH"}
        original=env_file.read_bytes()
        values,positions,lines=db_values(original)
        template,_,_=db_values((extracted/".env.example").read_bytes())
        db,user,password=(values["POSTGRES_DB"],values["POSTGRES_USER"],values["POSTGRES_PASSWORD"])
        if (not re.fullmatch(r"[A-Za-z0-9_]{1,63}",db)
                or not re.fullmatch(r"[A-Za-z0-9_]{1,63}",user)
                or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}",password)
                or db!=template["POSTGRES_DB"] or user!=template["POSTGRES_USER"]
                or template["POSTGRES_PASSWORD"]!=""):
            return {"status":"DB_GENERATION_INVARIANT_UNPROVEN"}
        if not all(values[k]==template[k] and dsn_matches(values[k],scheme,db,user,"")
                   for k,scheme in DSNS.items()):
            return {"status":"DSN_EMPTY_PASSWORD_INVARIANT_UNPROVEN"}
        old_lines=list(lines)
        for key,scheme in DSNS.items():
            i=positions[key]
            ending=b"\r\n" if lines[i].endswith(b"\r\n") else (
                b"\n" if lines[i].endswith(b"\n") else b"")
            uri=(scheme+"://"+quote(user,safe="")+":"+quote(password,safe="")+
                 "@db:5432/"+quote(db,safe=""))
            lines[i]=(key+"='"+uri+"'").encode("ascii")+ending
        if ({i for i,(before,after) in enumerate(zip(old_lines,lines)) if before!=after}
                != {positions[k] for k in DSNS} or len(old_lines)!=len(lines)):
            return {"status":"NON_DB_LINE_CHANGE_REFUSED"}
        fd,path=tempfile.mkstemp(prefix=".db-dsn-repair-",dir=env_file.parent)
        trial=Path(path)
        try:
            with os.fdopen(fd,"wb") as out:
                os.fchmod(out.fileno(),0o600)
                out.write(b"".join(lines))
                out.flush(); os.fsync(out.fileno())
            if not canonical_config(extracted,trial):
                return {"status":"CORRECTED_CONFIG_REJECTED"}
            # No concurrent input or state change can be overwritten.
            safe(env_file)
            if env_file.read_bytes()!=original or os.path.lexists(release/"current"):
                return {"status":"CONCURRENT_CHANGE_REFUSED"}
            os.replace(trial,env_file)
            sync_dir(env_file.parent)
            report={"status":"REPAIRED","operation_id":OPERATION,
                    "generated_password_present":True,
                    "template_dsn_password_empty":True,
                    "both_staged_dsn_passwords_empty":True,
                    "other_dsn_components_match":True,
                    "only_two_dsn_lines_changed":True,
                    "owner_values_unchanged":True,
                    "canonical_runtime_preflight_pass":True}
            put(repair_marker,pure(report)); sync_dir(root)
            return report
        finally:
            if os.path.lexists(trial): trial.unlink()
try:
    print(json.dumps(repair(),separators=(",",":")))
except Exception:
    print('{"status":"REPAIR_UNKNOWN"}')
"""


def repair(control):
    try:
        raw=transport_for(control).call(fixed_command(REPAIR),b"",180)
        data=json.loads(raw)
        allowed={"status","operation_id","generated_password_present",
                 "template_dsn_password_empty","both_staged_dsn_passwords_empty",
                 "other_dsn_components_match","only_two_dsn_lines_changed",
                 "owner_values_unchanged","canonical_runtime_preflight_pass"}
        if not isinstance(data,dict) or set(data)-allowed:
            raise ValueError("invalid response")
        if not re.fullmatch(r"[A-Z_]{1,80}",data.get("status","")):
            raise ValueError("invalid status")
        if data["status"]=="REPAIRED":
            if (set(data)!=allowed or data["operation_id"]!=OPERATION
                    or any(data[x] is not True for x in allowed-{"status","operation_id"})):
                raise ValueError("unproven repair")
        return data
    except Exception:
        return {"status":"REPAIR_UNKNOWN"}
