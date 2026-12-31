"""Reconcile official webhook readback; conditional canonical --if-free once."""
import json
import re
from . import release_apply_recovery as recovery
from . import release_apply as prior

WEBHOOK_CHECK = r"""
import json,os,re,sys
from urllib.request import build_opener,ProxyHandler,HTTPRedirectHandler,Request
from urllib.error import HTTPError
class NoRedirect(HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs): return None
expected="https://api.efhc.link/api/tg/webhook"
token=os.environ.get("TELEGRAM_BOT_TOKEN",os.environ.get("BOT_TOKEN","")).strip()
secret=os.environ.get("TELEGRAM_WEBHOOK_SECRET",os.environ.get("WEBHOOK_SECRET","")).strip()
path_ok=os.environ.get("TELEGRAM_WEBHOOK_PATH","") in ("","/api/tg/webhook")
url_ok=os.environ.get("TELEGRAM_WEBHOOK_URL","") in ("",expected)
token_format=bool(re.fullmatch(r"\d+:[A-Za-z0-9_-]+",token))
secret_format=bool(re.fullmatch(r"[A-Za-z0-9_-]{1,256}",secret))
config=path_ok and url_ok and token_format and secret_format
result={"config_ok":config,"path_ok":path_ok,"url_ok":url_ok,
        "token_format":token_format,"secret_format":secret_format,
        "webhook":"UNAVAILABLE","probe":"NOT_RUN"}
try:
 if not config:
  print(json.dumps(result));sys.exit(0)
 opener=build_opener(ProxyHandler({}),NoRedirect())
 def request(url,data=None,headers=None):
  req=Request(url,data,headers or {})
  try:
   with opener.open(req,timeout=15) as response:
    return response.status,json.loads(response.read(8193))
  except HTTPError as error:
   with error:
    try: return error.code,json.loads(error.read(8193))
    except Exception: return error.code,None
 status,info=request("https://api.telegram.org/bot"+token+"/getWebhookInfo")
 if status==200 and isinstance(info,dict) and info.get("ok") is True:
  current=info.get("result",{}).get("url")
  if isinstance(current,str):
   result["webhook"]="EXPECTED" if current==expected else ("EMPTY" if not current else "FOREIGN")
 status,body=request(expected,b"[]",{"Content-Type":"application/json",
                    "X-Telegram-Bot-Api-Secret-Token":secret})
 result["probe"]="PASS" if status==400 and body=={"detail":"INVALID_TELEGRAM_UPDATE"} else "HTTP_"+str(status)
except Exception:
 if result["probe"]=="NOT_RUN": result["probe"]="NETWORK_OR_DATA_ERROR"
print(json.dumps(result,separators=(",",":")))
"""

SCRIPT = recovery.recovery_paths(prior.POST_COMMON) + r"""
import ssl
check_code = WEBHOOK_CHECK
marker = post_dir / "webhook-reconcile.json"
def run(argv, timeout):
    result=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,timeout=timeout,
                          env=COMMAND_ENV,close_fds=True)
    return result.returncode,(result.stdout+result.stderr)[:16384].decode("utf-8","replace")
def safe_status():
    if not successful_worker(): raise ValueError("install unproven")
    report=post_status()
    if not all(report.get(field) is True for field in
               ("health_ok","db_local","https_app","https_api","bot_identity")):
        raise ValueError("postcheck unproven")
def check():
    project_path=release/"shared/compose-project"
    safe(project_path)
    if project_path.stat().st_size>128: raise ValueError("project")
    project=project_path.read_text("ascii").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}",project):
        raise ValueError("project")
    rc,out=run(["/usr/bin/docker","ps","--filter",
                "label=com.docker.compose.project="+project,
                "--filter","label=com.docker.compose.service=backend",
                "--format","{{.ID}}"],20)
    ids=out.splitlines()
    if rc or len(ids)!=1 or not re.fullmatch(r"[a-f0-9]{12,64}",ids[0]):
        raise ValueError("backend")
    rc,out=run(["/usr/bin/docker","exec",ids[0],"python","-c",check_code],45)
    data=json.loads(out)
    if (rc or set(data)!={"config_ok","path_ok","url_ok","token_format","secret_format","webhook","probe"}
            or any(type(data[k]) is not bool for k in ("config_ok","path_ok","url_ok","token_format","secret_format"))
            or data["webhook"] not in {"EXPECTED","EMPTY","FOREIGN","UNAVAILABLE"}
            or not re.fullmatch(r"(?:PASS|NOT_RUN|NETWORK_OR_DATA_ERROR|HTTP_[1-5][0-9]{2})",data["probe"])):
        raise ValueError("readback")
    return data
def classify(output):
    for text,code in (
        ("The configured webhook differs","CONFIG_ROUTE_MISMATCH"),
        ("Invalid Telegram bot credentials","CREDENTIAL_FORMAT_INVALID"),
        ("HTTPS webhook or its secret failed","NO_WRITE_PROBE_FAILED"),
        ("Telegram could not read the current webhook","READBACK_FAILED"),
        ("Telegram did not confirm the webhook update","SET_NOT_CONFIRMED"),
        ("accepted the update, but webhook readback failed","SET_READBACK_FAILED"),
        ("webhook readback differs","READBACK_MISMATCH"),
        ("Telegram уже использует другой webhook","FOREIGN_PRESERVED"),
        ("Telegram confirmed https://api.efhc.link/api/tg/webhook.","CANONICAL_CONFIRMED"),
    ):
        if text in output: return code
    return "CANONICAL_UNKNOWN"
def record(value):
    temp=post_dir/".webhook-reconcile-next"
    put(temp,pure(value));os.replace(temp,marker);sync_dir(post_dir)
def reconcile():
    safe_status()
    before=check()
    if before["webhook"]=="EXPECTED":
        return {"status":"CONFIRMED","before":before}
    if before["webhook"]=="FOREIGN":
        return {"status":"FOREIGN_PRESERVED","before":before}
    if before["webhook"]!="EMPTY" or before["probe"]!="PASS" or not before["config_ok"]:
        return {"status":"READ_ONLY_BLOCKED","before":before}
    if os.path.lexists(marker):
        # Prior ambiguous invocation cannot be silently repeated.
        state=read_metadata(marker)
        return {"status":"PREVIOUS_ATTEMPT_NO_RETRY","before":before}
    put(marker,pure({"status":"ATTEMPTED"}));sync_dir(post_dir)
    webhook=release/"current/scripts/release/set_telegram_webhook.sh"
    rc,out=run(["/bin/bash",str(webhook),"--if-free"],90)
    category=classify(out)
    after=check()
    result={"status":"CONFIRMED" if after["webhook"]=="EXPECTED" else
            "FOREIGN_PRESERVED" if after["webhook"]=="FOREIGN" else "UNCONFIRMED",
            "before":before,"after":after,"canonical_category":category,
            "canonical_exit_ok":rc==0}
    record(result)
    return result
try:
    print(json.dumps(reconcile(),separators=(",",":")))
except Exception:
    print('{"status":"UNKNOWN_NO_RETRY"}')
"""


def diagnose(control):
    try:
        command=recovery.fixed_command("WEBHOOK_CHECK="+repr(WEBHOOK_CHECK)+"\n"+SCRIPT)
        data=json.loads(prior.transport_for(control).call(command,b"",180))
        states={"CONFIRMED","FOREIGN_PRESERVED","READ_ONLY_BLOCKED",
                "PREVIOUS_ATTEMPT_NO_RETRY","UNCONFIRMED","UNKNOWN_NO_RETRY"}
        if not isinstance(data,dict) or data.get("status") not in states:
            raise ValueError("invalid status")
        if set(data)-{"status","before","after","canonical_category","canonical_exit_ok"}:
            raise ValueError("invalid response")
        for key in ("before","after"):
            if key in data:
                item=data[key]
                if (set(item)!={"config_ok","path_ok","url_ok","token_format","secret_format","webhook","probe"}
                        or any(type(item[k]) is not bool for k in ("config_ok","path_ok","url_ok","token_format","secret_format"))
                        or item["webhook"] not in {"EXPECTED","EMPTY","FOREIGN","UNAVAILABLE"}
                        or not re.fullmatch(r"(?:PASS|NOT_RUN|NETWORK_OR_DATA_ERROR|HTTP_[1-5][0-9]{2})",item["probe"])):
                    raise ValueError("invalid readback")
        if "canonical_category" in data and not re.fullmatch(r"[A-Z_]{1,64}",data["canonical_category"]):
            raise ValueError("invalid category")
        if "canonical_exit_ok" in data and type(data["canonical_exit_ok"]) is not bool:
            raise ValueError("invalid exit")
        return data
    except Exception:
        return {"status":"UNKNOWN_NO_RETRY"}
