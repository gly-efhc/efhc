"""Bounded OWNER-approved RELEASE 1.0.1 public-root configuration correction."""
import json
import threading
import time
from . import release_apply as prior
from . import release_apply_recovery as recovery

SOURCE_101 = '7b9e2eaa450541bba45ad806a4b9ac2449f175a0'
VERSION_101 = '1.0.1'
POLICY = r'''
import json, os, re, stat, sys
from pathlib import Path
mode=sys.argv[1]
if mode == 'stage':
    src,dst=map(Path,sys.argv[2:4]); s=src.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or stat.S_IMODE(s.st_mode)!=0o600 or s.st_size>1048576: raise ValueError('unsafe env')
    raw=src.read_bytes(); lines=raw.splitlines(keepends=True)
    hits=[i for i,l in enumerate(lines) if re.match(rb'^[ \t]*WEBAPP_URL[ \t]*=',l)]
    if len(hits)!=1: raise ValueError('ambiguous root')
    i=hits[0]; old=lines[i].rstrip(b'\r\n')
    if old not in (b'WEBAPP_URL=${APP_URL}/app', b'WEBAPP_URL="https://efhc.link/app"', b'WEBAPP_URL=https://efhc.link/app', b"WEBAPP_URL='https://efhc.link/app'"): raise ValueError('unexpected root')
    lines[i]=b'WEBAPP_URL=https://efhc.link'+(b'\r\n' if lines[i].endswith(b'\r\n') else b'\n' if lines[i].endswith(b'\n') else b'')
    if sum(a!=b for a,b in zip(raw.splitlines(keepends=True),lines))!=1: raise ValueError('unrelated env change')
    fd=os.open(dst,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as f: f.write(b''.join(lines)); f.flush(); os.fsync(f.fileno())
elif mode == 'compare':
    before,after=(json.loads(Path(p).read_bytes()) for p in sys.argv[2:4])
    for service in ('backend','scheduler','migrate'):
        env=before['services'][service]['environment']
        if env.get('WEBAPP_URL')!='https://efhc.link/app': raise ValueError('unexpected compose root')
        env['WEBAPP_URL']='https://efhc.link'
    if before!=after:
        old_path,new_path=sys.argv[4:6]
        a=before.get('x-runtime'); b=after.get('x-runtime')
        def path_pair(x,y):
            if type(x) is str and type(y) is str: return x==old_path and y==new_path
            if isinstance(x,list) and isinstance(y,list) and len(x)==len(y)==1: return path_pair(x[0],y[0])
            if isinstance(x,dict) and isinstance(y,dict) and 'path' in x and 'path' in y:
                xx=dict(x); yy=dict(y); return path_pair(xx.pop('path'),yy.pop('path')) and xx==yy
            return False
        if not (isinstance(a,dict) and isinstance(b,dict) and 'env_file' in a and 'env_file' in b and path_pair(a['env_file'],b['env_file'])): raise ValueError('unapproved compose difference')
        a['env_file']=b['env_file']
        if before!=after: raise ValueError('unrelated compose change')
else: raise ValueError('invalid mode')
'''
PROBE = r'''
import json,sys
from app.core.config_core import get_settings
from app.identity.telegram_referral_invite import _web_root
from app.bot.keyboards import kb_start_entry
from app.services.referral_service import build_referral_link
expected=sys.argv[1]
s=get_settings()
assert s.BOT_USERNAME.casefold()=='efhc_bot' and s.BOT_TOKEN
assert s.WEBAPP_URL==expected
assert _web_root()==expected.rstrip('/')+'/'
rows=kb_start_entry().inline_keyboard
assert rows[0][0].web_app.url==expected.rstrip('/')+'/'
assert rows[1][0].web_app.url==expected.rstrip('/')+'/faq'
assert build_referral_link('PROBE00000')=='https://t.me/'+s.BOT_USERNAME+'?start=ref_PROBE00000'
'''
BOT = r'''
import json,os,sys
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
class NoRedirect(HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs): return None
try:
 token=os.environ['TELEGRAM_BOT_TOKEN']; opener=build_opener(ProxyHandler({}),NoRedirect())
 def method(name,payload=None):
  req=Request('https://api.telegram.org/bot'+token+'/'+name,data=None if payload is None else json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
  with opener.open(req,timeout=12) as r: data=json.loads(r.read(16385))
  if data.get('ok') is not True: raise ValueError('api')
  return data['result']
 me=method('getMe'); assert me.get('is_bot') is True and me.get('username','').casefold()=='efhc_bot'
 commands=method('getMyCommands'); assert isinstance(commands,list)
 faq_only=len(commands)==1 and commands[0].get('command')=='faq' and commands[0].get('description')=='FAQ'
 if faq_only and sys.argv[1]=='cleanup':
  assert method('deleteMyCommands',{}) is True
  commands=method('getMyCommands'); assert commands==[]
 menu=method('getChatMenuButton'); assert menu.get('type') in ('default','commands','web_app')
 print(json.dumps({'bot_identity':True,'inline_enabled':me.get('supports_inline_queries') is True,'groups_enabled':me.get('can_join_groups') is True,'manual_faq_removed':faq_only and sys.argv[1]=='cleanup','commands_empty':commands==[],'menu_type':menu['type']},separators=(',',':')))
except Exception: sys.exit(1)
'''
SHELL = r'''
set -euo pipefail
umask 077
script_dir=/opt/efhc/current/scripts/release
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
prepare_release_home; active_release
[[ "$active_identity" == "$1" && "$active_version" == "$2" ]] || exit 1
use_project existing; use_managed_env; managed_env="$EFHC_ENV_FILE"; check_private_file "$managed_env"
root="$active"; cd -- "$root"; release_config "$active_identity"
pending="$release_home/shared/domain-change.pending"
[[ ! -e "$pending" && ! -L "$pending" ]] || exit 1
[[ ! -f "$release_home/update.state" || "$(head -n 1 -- "$release_home/update.state")" == SUCCESS ]] || exit 1
probe_code="$4"
probe() { "${compose[@]}" exec -T backend python -c "$probe_code" "$1"; }
# HEAD selects only status/type. No credentials, user records or media sent to logs.
http() { curl --silent --show-error --head --max-time 10 --resolve efhc.link:443:127.0.0.1 -o /dev/null -w '%{http_code} %{content_type}' "https://efhc.link$1"; }
root_video="$(http /assets/referral-invite/efhc-daily-earth.mp4)"
root_thumb="$(http /assets/referral-invite/efhc-city-lights-thumb.jpg)"
root_faq="$(http /faq)"
old_video="$(http /app/assets/referral-invite/efhc-daily-earth.mp4)"
old_thumb="$(http /app/assets/referral-invite/efhc-city-lights-thumb.jpg)"
old_faq="$(http /app/faq)"
[[ "$root_video" == '200 video/mp4'* && "$root_thumb" == '200 image/jpeg'* && "$root_faq" == '200 text/html'* ]] || { printf 'ROOT_ASSETS_UNPROVEN\n'; exit 0; }
if probe https://efhc.link; then
 printf 'ALREADY_ROOT\n'
else
 probe https://efhc.link/app || { printf 'PRECONDITION_UNPROVEN\n'; exit 0; }
 [[ "$old_video" != '200 video/mp4'* && "$old_thumb" != '200 image/jpeg'* ]] || { printf 'OLD_PATH_FAILURE_UNPROVEN\n'; exit 0; }
 printf 'BAD_NESTED_PATH_CONFIRMED\n'
 scratch="$(mktemp -d "$release_home/shared/.referral-root.XXXXXXXX")"; applying=false
 restart() { "${compose[@]}" up --detach --no-deps --force-recreate --no-build --wait --wait-timeout 240 backend scheduler && verify_runtime && verify_https; }
 cleanup() {
  local result=$?; trap - EXIT
  if "$applying"; then
   if mv -T -- "$scratch/previous.env" "$managed_env" && (export EFHC_ENV_FILE="$managed_env"; release_config "$active_identity" && restart); then rm -f -- "$pending"; printf 'ROLLED_BACK\n'; else printf 'ROLLBACK_NEEDS_ATTENTION\n'; exit 1; fi
  fi
  rm -rf -- "$scratch"; exit "$result"
 }
 trap cleanup EXIT; trap 'exit 130' INT; trap 'exit 143' TERM
 db_before="$(database_volumes)"; [[ -n "$db_before" && "$db_before" != *$'\n'* ]] || exit 1
 db_id_before="$("${compose[@]}" ps -q db)"; [[ -n "$db_id_before" ]] || exit 1
 "${compose[@]}" config --format json > "$scratch/current.json"
 python3 -I -B -c "$3" stage "$managed_env" "$scratch/next.env"
 export EFHC_ENV_FILE="$scratch/next.env"; release_config "$active_identity"
 "${compose[@]}" config --format json > "$scratch/next.json"
 python3 -I -B -c "$3" compare "$scratch/current.json" "$scratch/next.json" "$managed_env" "$scratch/next.env"
 printf 'ONLY_WEBAPP_ROOT_CHANGED\n'
 install -m 600 -- "$managed_env" "$scratch/previous.env"; printf '%s\n' "$scratch" > "$pending"
 applying=true; mv -T -- "$scratch/next.env" "$managed_env"; export EFHC_ENV_FILE="$managed_env"; release_config "$active_identity"
 restart; probe https://efhc.link
 [[ "$(database_volumes)" == "$db_before" && "$("${compose[@]}" ps -q db)" == "$db_id_before" ]] || exit 1
 rm -f -- "$pending"; applying=false
 printf 'ROOT_REPAIRED_DB_UNCHANGED_HEALTHY\n'
fi
# Only the known manually added default FAQ command, not application-generated buttons.
if ! "${compose[@]}" exec -T backend python -c "$5" cleanup; then printf 'BOT_SETTINGS_UNVERIFIED\n'; fi
'''
COMMON = recovery.recovery_paths(prior.POST_COMMON) + r'''
ref_dir=root/'referral-root-repair-101'
ref_state=ref_dir/'status.json'
ref_work=ref_dir/'work.py'
def ref_save(data):
    temp=ref_dir/'.next'; put(temp,pure(data)); os.replace(temp,ref_state); sync_dir(ref_dir)
def ref_status():
    if not os.path.lexists(ref_dir): return {'status':'NOT_STARTED'}
    safe(ref_dir,True); return read_metadata(ref_state)
'''
START=COMMON+r'''
if os.path.lexists(ref_dir): print(json.dumps(ref_status(),separators=(',',':'))); raise SystemExit(0)
ref_dir.mkdir(mode=0o700); put(ref_work,WORK_CODE.encode('utf-8')); ref_save({'status':'PENDING'}); sync_dir(root)
subprocess.run(['/usr/bin/systemd-run','--quiet','--no-block','--unit=efhc-referral-root-repair-101','--property=Type=exec','--property=RuntimeMaxSec=780','--property=StandardOutput=null','--property=StandardError=null','--property=UMask=0077','/usr/bin/python3','-I','-B',str(ref_work)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=30,env=COMMAND_ENV)
print(json.dumps(ref_status(),separators=(',',':')))
'''
STATUS=COMMON+r'''
print(json.dumps(ref_status(),separators=(',',':')))
'''
WORK=COMMON+r'''
if ref_status()!={'status':'PENDING'}: raise SystemExit(1)
ref_save({'status':'RUNNING'})
try:
    p=subprocess.run(['/bin/bash','-c',SHELL_CODE,'efhc-referral-root',SOURCE_NEW,VERSION_NEW,POLICY_CODE,PROBE_CODE,BOT_CODE],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=710,env=COMMAND_ENV,close_fds=True)
    lines=p.stdout.decode('ascii').splitlines()
    if p.returncode==0 and {'BAD_NESTED_PATH_CONFIRMED','ONLY_WEBAPP_ROOT_CHANGED','ROOT_REPAIRED_DB_UNCHANGED_HEALTHY'}<=set(lines):
        result={'status':'SUCCEEDED','bad_nested_path_confirmed':True,'only_root_changed':True,'db_unchanged':True,'health_ok':True}
    elif p.returncode==0 and 'ALREADY_ROOT' in lines: result={'status':'ALREADY_ROOT'}
    elif 'ROLLBACK_NEEDS_ATTENTION' in lines: result={'status':'ROLLBACK_NEEDS_ATTENTION'}
    elif 'ROLLED_BACK' in lines: result={'status':'ROLLED_BACK'}
    elif 'ONLY_WEBAPP_ROOT_CHANGED' in lines: result={'status':'RECONCILE_REQUIRED'}
    else: result={'status':'BLOCKED_BEFORE_CHANGE','reason':next((x for x in lines if x in {'ROOT_ASSETS_UNPROVEN','PRECONDITION_UNPROVEN','OLD_PATH_FAILURE_UNPROVEN'}),'GUARD_FAILED')}
    if result['status'] in {'SUCCEEDED','ALREADY_ROOT'}:
        for l in lines:
            try: bot=json.loads(l)
            except ValueError: continue
            if isinstance(bot,dict) and set(bot)=={'bot_identity','inline_enabled','groups_enabled','manual_faq_removed','commands_empty','menu_type'} and all(type(bot[k]) is bool for k in bot if k!='menu_type') and bot['menu_type'] in {'default','commands','web_app'}: result['bot']=bot
        if 'bot' not in result: result['bot_settings_unverified']=True
    ref_save(result)
except Exception: ref_save({'status':'RECONCILE_REQUIRED'})
'''

def read_result(raw):
    data=json.loads(raw)
    if not isinstance(data,dict) or data.get('status') not in {'NOT_STARTED','PENDING','RUNNING','SUCCEEDED','ALREADY_ROOT','BLOCKED_BEFORE_CHANGE','ROLLED_BACK','ROLLBACK_NEEDS_ATTENTION','RECONCILE_REQUIRED'}: raise ValueError('status')
    if set(data)-{'status','bad_nested_path_confirmed','only_root_changed','db_unchanged','health_ok','bot','bot_settings_unverified','reason'}: raise ValueError('fields')
    if data['status']=='SUCCEEDED' and not all(data.get(k) is True for k in ('bad_nested_path_confirmed','only_root_changed','db_unchanged','health_ok')): raise ValueError('proof')
    if 'bot' in data:
        bot=data['bot']
        if not isinstance(bot,dict) or set(bot)!={'bot_identity','inline_enabled','groups_enabled','manual_faq_removed','commands_empty','menu_type'} or not all(type(bot[k]) is bool for k in bot if k!='menu_type') or bot['menu_type'] not in {'default','commands','web_app'}: raise ValueError('bot fields')
    if 'reason' in data and data['reason'] not in {'ROOT_ASSETS_UNPROVEN','PRECONDITION_UNPROVEN','OLD_PATH_FAILURE_UNPROVEN','GUARD_FAILED'}: raise ValueError('reason')
    return data

def start(control):
    def watch():
        try:
            transport=prior.transport_for(control)
            work=recovery.constants()+'SOURCE_NEW='+repr(SOURCE_101)+'\nVERSION_NEW='+repr(VERSION_101)+'\nSHELL_CODE='+repr(SHELL)+'\nPOLICY_CODE='+repr(POLICY)+'\nPROBE_CODE='+repr(PROBE)+'\nBOT_CODE='+repr(BOT)+'\n'+WORK
            result=read_result(transport.call(recovery.fixed_command('WORK_CODE='+repr(work)+'\n'+START),b'',60))
            recovery.publish('BRIDGE_REFERRAL_ROOT_REPAIR',result)
            while result['status'] in {'PENDING','RUNNING'}:
                time.sleep(10)
                nxt=read_result(transport.call(recovery.fixed_command(STATUS),b'',40))
                if nxt!=result: recovery.publish('BRIDGE_REFERRAL_ROOT_REPAIR',nxt); result=nxt
        except Exception: print('BRIDGE_REFERRAL_ROOT_UNKNOWN_NO_RETRY',flush=True)
    threading.Thread(target=watch,daemon=True).start()
