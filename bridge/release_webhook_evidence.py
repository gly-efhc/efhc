"""Read-only actual webhook error-envelope evidence, no raw response/source."""
import json
import re
from . import release_apply_recovery as recovery
from . import release_apply as prior

CHECK = r"""
import ast,json,os,re
from pathlib import Path
from urllib.request import build_opener,ProxyHandler,HTTPRedirectHandler,Request
from urllib.error import HTTPError
class NoRedirect(HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs): return None
target="https://api.efhc.link/api/tg/webhook"
secret=os.environ.get("TELEGRAM_WEBHOOK_SECRET",os.environ.get("WEBHOOK_SECRET","")).strip()
token=os.environ.get("TELEGRAM_BOT_TOKEN",os.environ.get("BOT_TOKEN","")).strip()
out={"source_hits":[],"body_type":"UNKNOWN","top_keys":[],"exact_code_paths":[],
     "legacy_exact":False,"probe_status":0,"webhook":"UNAVAILABLE"}
try:
 import app
 base=Path(app.__file__).resolve().parent
 for path in base.rglob("*.py"):
  if path.stat().st_size>1024*1024: continue
  try:
   text=path.read_text("utf-8")
   if "INVALID_TELEGRAM_UPDATE" not in text: continue
   tree=ast.parse(text)
   for node in ast.walk(tree):
    if isinstance(node,ast.Constant) and node.value=="INVALID_TELEGRAM_UPDATE":
     out["source_hits"].append({"file":str(path.relative_to(base)),"line":node.lineno})
  except Exception: continue
 out["source_hits"]=out["source_hits"][:8]
except Exception: pass
try:
 if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}",secret) or not re.fullmatch(r"\d+:[A-Za-z0-9_-]+",token):
  raise ValueError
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
   out["webhook"]="EXPECTED" if current==target else ("EMPTY" if not current else "FOREIGN")
 code,body=request(target,b"[]",{"Content-Type":"application/json",
                                "X-Telegram-Bot-Api-Secret-Token":secret})
 out["probe_status"]=code
 out["body_type"]=type(body).__name__.upper()
 known={"detail","error","code","message","error_code","status","success","data","errors","type"}
 if isinstance(body,dict):
  out["top_keys"]=sorted(set(body)&known)
  out["unknown_top_keys"]=len(set(body)-known)
 def walk(obj,path,depth=0):
  if depth>4: return
  if obj=="INVALID_TELEGRAM_UPDATE":
   out["exact_code_paths"].append(".".join(path))
  elif isinstance(obj,dict):
   for key,value in obj.items():
    if key in known: walk(value,path+[key],depth+1)
  elif isinstance(obj,list):
   for value in obj[:5]: walk(value,path+["LIST"],depth+1)
 walk(body,[])
 out["legacy_exact"]=body=={"detail":"INVALID_TELEGRAM_UPDATE"}
except Exception: pass
print(json.dumps(out,separators=(",",":")))
"""

SCRIPT = recovery.recovery_paths(prior.POST_COMMON) + r"""
if not successful_worker():
    raise ValueError("unproven installed release")
project_path=release/"shared/compose-project"
safe(project_path)
if project_path.stat().st_size>128: raise ValueError("project")
project=project_path.read_text("ascii").strip()
if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}",project):
    raise ValueError("project")
result=subprocess.run(["/usr/bin/docker","ps","--filter",
    "label=com.docker.compose.project="+project,"--filter",
    "label=com.docker.compose.service=backend","--format","{{.ID}}"],
    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=20,env=COMMAND_ENV)
ids=result.stdout.decode("ascii").splitlines()
if len(ids)!=1 or not re.fullmatch(r"[a-f0-9]{12,64}",ids[0]):
    raise ValueError("backend identity")
result=subprocess.run(["/usr/bin/docker","exec",ids[0],"python","-c",CHECK_CODE],
    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=50,env=COMMAND_ENV)
if not 0<len(result.stdout)<=4096: raise ValueError("result")
print(result.stdout.decode("ascii").strip())
"""


def evidence(control):
    try:
        command=recovery.fixed_command("CHECK_CODE="+repr(CHECK)+"\n"+SCRIPT)
        raw=prior.transport_for(control).call(command,b"",90)
        data=json.loads(raw)
        allowed={"source_hits","body_type","top_keys","unknown_top_keys",
                 "exact_code_paths","legacy_exact","probe_status","webhook"}
        keys={"detail","error","code","message","error_code","status",
              "success","data","errors","type","LIST"}
        if not isinstance(data,dict) or set(data)-allowed:
            raise ValueError("invalid output")
        if (data.get("body_type") not in {"DICT","LIST","STR","NONETYPE","UNKNOWN"}
                or type(data.get("probe_status")) is not int
                or type(data.get("legacy_exact")) is not bool
                or data.get("webhook") not in {"EXPECTED","EMPTY","FOREIGN","UNAVAILABLE"}):
            raise ValueError("invalid flags")
        if any(x not in keys for x in data.get("top_keys",[])):
            raise ValueError("invalid keys")
        if any(not all(x in keys for x in p.split("."))
               for p in data.get("exact_code_paths",[])):
            raise ValueError("invalid paths")
        for hit in data.get("source_hits",[]):
            if set(hit)!={"file","line"} or not re.fullmatch(r"[A-Za-z0-9_./-]+\.py",hit["file"]) or type(hit["line"]) is not int:
                raise ValueError("invalid source location")
        return data
    except Exception:
        return {"status":"UNKNOWN"}
