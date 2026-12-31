"""Read-only canonical first-install reconciliation; no raw errors or ENV."""
import json
import re
from .release_apply import fixed_command, transport_for, COMMON

DIAGNOSE = COMMON + r"""
import contextlib, tempfile, types
def flag(path):
    return os.path.lexists(path)
def count_dir(path):
    if not path.exists():
        return 0
    if path.is_symlink() or not path.is_dir():
        return -1
    return sum(1 for _ in path.iterdir())
def call(argv, timeout=90):
    result=subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout,
                          env=COMMAND_ENV, close_fds=True)
    # All subprocess output remains VPS-local; only fixed reason categories
    # or safe booleans/counters are emitted by this diagnostic.
    return result.returncode, (result.stdout+result.stderr)[:32768].decode("utf-8","replace")
def reason(text):
    codes = (
        ("Системное время не синхронизировано","NTP_UNSYNCHRONIZED"),
        ("Порт 80 занят","PORT_80_UNAVAILABLE"),
        ("Порт 443 занят","PORT_443_UNAVAILABLE"),
        ("registry-1.docker.io","DOCKER_REGISTRY_UNAVAILABLE"),
        ("pypi.org","PYPI_UNAVAILABLE"),
        ("registry.npmjs.org","NPM_REGISTRY_UNAVAILABLE"),
        ("download.docker.com","DOCKER_APT_UNAVAILABLE"),
        ("Недостаточно диска","STORAGE_INSUFFICIENT"),
        ("Требуется Ubuntu","OS_UNSUPPORTED"),
        ("Архитектура не поддерживается","ARCH_UNSUPPORTED"),
        ("Systemd недоступен","SYSTEMD_UNAVAILABLE"),
        ("Нет прав на каталог назначения","DESTINATION_PERMISSION"),
        ("Каталог назначения является символьной ссылкой","DESTINATION_SYMLINK"),
        ("Заполните или исправьте параметры","ENV_INVALID"),
        ("Невозможно проверить формат ENV","ENV_INVALID"),
        ("Невозможно прочитать ENV","ENV_UNAVAILABLE"),
        ("Не удалось подтвердить готовность ресурсов хоста","HOST_RESOURCE_UNKNOWN"),
    )
    for marker, code in codes:
        if marker in text:
            return code
    return "UNKNOWN"
def verify_inputs():
    archive=Path(SIGNED)
    safe(archive)
    if digest(archive)!=SIGNED_SHA: raise ValueError("archive")
    run=bundle/"SFX_EFHC_0001.run"
    checksum=bundle/"SFX_EFHC_0001.run.sha256"
    signature=bundle/"SFX_EFHC_0001.run.sig"
    keyring=bundle/"RELEASE-trusted.gpg"
    verifier=bundle/"sfx_verify.py"
    for path in (run,checksum,signature,keyring,verifier,env_file):
        safe(path)
    if digest(run)!=SFX_SHA or digest(signature)!=SIGNATURE_SHA or digest(keyring)!=KEYRING_SHA:
        raise ValueError("signed pins")
    code=verifier.read_bytes()
    if hashlib.sha1(("blob %d\0"%len(code)).encode()+code).hexdigest()!=VERIFIER_BLOB:
        raise ValueError("verifier")
    module=types.ModuleType("trusted_sfx_verifier")
    module.__file__=str(verifier)
    with open(os.devnull,"w") as quiet:
        with contextlib.redirect_stdout(quiet),contextlib.redirect_stderr(quiet):
            exec(compile(code,str(verifier),"exec"),module.__dict__)
    return run,checksum,signature,keyring,module
def diagnose():
    report={
        "release_home":flag(release),
        "release_current":flag(release/"current"),
        "managed_env":flag(release/"shared/release.env"),
        "compose_project":flag(release/"shared/compose-project"),
        "backup_key":flag(release/"shared/backup.key"),
        "update_lock":flag(release/"update.lock"),
        "update_state":flag(release/"update.state"),
        "release_count":count_dir(release/"releases"),
        "package_count":count_dir(release/"packages"),
        "staged_env":flag(env_file),
        "host_preflight":"NOT_RUN","env_preflight":"NOT_RUN",
    }
    rc,out=call(["/usr/bin/timedatectl","show","--property=NTPSynchronized","--value"],15)
    report["ntp_sync"]=rc==0 and out.strip()=="yes"
    rc,out=call(["/usr/bin/timedatectl","show","--property=NTP","--value"],15)
    report["ntp_enabled"]=rc==0 and out.strip()=="yes"
    rc,out=call(["/usr/bin/docker","ps","-a","--filter","name=efhc","--format","{{.ID}}"],20)
    report["efhc_container_count"]=len(out.splitlines()) if rc==0 else -1
    rc,out=call(["/usr/bin/docker","volume","ls","--filter","name=efhc","--format","{{.Name}}"],20)
    report["efhc_volume_count"]=len(out.splitlines()) if rc==0 else -1
    rc,out=call(["/usr/bin/systemctl","show","efhc-bridge-"+OPERATION,
                 "--property=ActiveState","--value"],15)
    report["unit_active"]=rc==0 and out.strip() in {"active","activating"}
    # Reconcile canonical preflight only: no --apply, no installer command.
    # Signed verifier/authenticated extraction is needed to use the actual
    # approved package's preflight, not an assumed prior source version.
    try:
        run,checksum,signature,keyring,verifier=verify_inputs()
        with tempfile.TemporaryDirectory(prefix="diagnose-",dir=root/"work") as temporary:
            work=Path(temporary)
            with open(os.devnull,"w") as quiet:
                with contextlib.redirect_stdout(quiet),contextlib.redirect_stderr(quiet):
                    candidate=verifier.authenticate(work,run,checksum,signature,keyring,FINGERPRINT)
            stage=work/"stage"; extracted=work/"release"
            rc,out=call(["/bin/bash",str(candidate),"--noexec","--target",str(stage)])
            if rc: raise ValueError("extract")
            packages=list(stage.glob("EFHC_Bot_v*.zip"))
            if len(packages)!=1: raise ValueError("inventory")
            package=packages[0]
            rc,out=call(["/usr/bin/python3","-B","-s",str(stage/"release_package.py"),
                         "verify",str(package),str(package)+".sha256","--extract",str(extracted)])
            if rc: raise ValueError("package verification")
            metadata=json.loads((extracted/"RELEASE_METADATA.json").read_bytes())
            if metadata.get("source_commit")!=SOURCE: raise ValueError("source pin")
            scripts=extracted/"scripts/release"
            rc,out=call(["/usr/bin/python3","-B","-s",str(scripts/"deployment_preflight.py"),
                         "--profile",str(env_file)])
            if rc or out.strip()!="production":
                report["env_preflight"]=reason(out) if rc else "PROFILE_NOT_PRODUCTION"
                return report
            report["env_preflight"]="PASS"
            rc,out=call(["/usr/bin/python3","-B","-s",str(scripts/"host_preflight.py"),
                         str(package),str(release),"production","install"],90)
            report["host_preflight"]="PASS" if rc==0 else reason(out)
    except Exception:
        report["diagnostic"]="SIGNED_PREFLIGHT_UNKNOWN"
    return report
try:
    print(json.dumps(diagnose(),separators=(",",":")))
except Exception:
    print('{"status":"UNKNOWN"}')
"""


def diagnose(control):
    try:
        raw=transport_for(control).call(fixed_command(DIAGNOSE),b"",180)
        data=json.loads(raw)
        allowed={"release_home","release_current","managed_env","compose_project",
                 "backup_key","update_lock","update_state","release_count","package_count",
                 "staged_env","host_preflight","env_preflight","ntp_sync","ntp_enabled",
                 "efhc_container_count","efhc_volume_count","unit_active","diagnostic"}
        if data=={"status":"UNKNOWN"}:
            return data
        if not isinstance(data,dict) or set(data)-allowed:
            raise ValueError("invalid response")
        for key,val in data.items():
            if key in {"host_preflight","env_preflight","diagnostic"}:
                if not isinstance(val,str) or not re.fullmatch(r"[A-Z_0-9]{1,64}",val):
                    raise ValueError("invalid category")
            elif type(val) not in (bool,int):
                raise ValueError("invalid flag")
        return data
    except Exception:
        return {"status":"UNKNOWN"}
