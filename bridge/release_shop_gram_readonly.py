"""Exact signed RELEASE read-only data inventory; no endpoint or mutations."""
import json
import threading
from . import release_apply as prior
from . import release_apply_recovery as recovery
SOURCE_101 = '7b9e2eaa450541bba45ad806a4b9ac2449f175a0'
VERSION_101 = '1.0.1'
PROBE = "import json,re\nfrom app.release.database_connection import connect\ndef safe(v):\n    if v is None:return None\n    return v if isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_:-]{1,80}',v) else 'DETAIL_PRESENT'\ndef counts(x):\n    return {k:v for k,v in x.items() if safe(k)==k and type(v) is int} if isinstance(x,dict) else {}\ndef main():\n    result={};stage='order'\n    try:\n        with connect() as conn:\n            conn.set_session(readonly=True,autocommit=False)\n            with conn.cursor() as cur:\n                cur.execute(\"SET LOCAL statement_timeout='8s'\")\n                cur.execute(\"\"\"SELECT o.status,p.status,o.quantity_efhc::text,p.amount_asset_d8::text,p.external_tx_hash IS NOT NULL,o.tx_hash IS NOT NULL,o.paid_at::text,o.payment_error_log\n                    FROM efhc_core.shop_orders o JOIN efhc_core.payment_intents p ON p.id=1 AND p.idempotency_key=o.idempotency_key AND p.global_id=o.global_id\n                    WHERE o.id=1 AND o.global_id=88 AND p.purpose='shop_external'\"\"\")\n                row=cur.fetchone();result['order']=list(row[:7])+[safe(row[7])] if row else None\n                stage='inbox'\n                cur.execute(\"\"\"SELECT l.status,l.last_error,l.trusted_operation_at::text,l.processed_at::text\n                    FROM efhc_core.payment_intents p JOIN efhc_core.ton_inbox_logs l ON l.memo=p.payload OR l.tx_hash=p.external_tx_hash\n                    WHERE p.id=1 AND p.global_id=88 ORDER BY l.created_at DESC LIMIT 3\"\"\")\n                result['inbox']=[[safe(a),safe(b),c,d] for a,b,c,d in cur.fetchall()]\n                stage='ledger'\n                cur.execute(\"\"\"SELECT count(*),coalesce(sum(amount) FILTER(WHERE global_id=88),0)::text FROM efhc_core.efhc_transfers_log WHERE reason='shop_external_efhc_confirm' AND idempotency_key LIKE 'intent:1:shop_credit%%'\"\"\")\n                result['credit']=list(cur.fetchone())\n                stage='scheduler'\n                cur.execute(\"\"\"SELECT task_name,status,executed_at::text,error_text,payload FROM efhc_core.scheduler_task_log WHERE (task_name='check_ton_inbox' OR task_name LIKE 'ton_sdk_candidate_%') AND created_at>=now()-interval '35 minutes' ORDER BY created_at DESC LIMIT 6\"\"\")\n                recent=[]\n                for name,status,at,err,p in cur.fetchall():\n                    j={'task':safe(name),'status':safe(status),'at':at,'error':safe(err)}\n                    if isinstance(p,str):\n                        try:p=json.loads(p)\n                        except Exception:p={}\n                    if isinstance(p,dict):\n                        recent_tail=p.get('recent_tail')\n                        if isinstance(recent_tail,dict):\n                            j['recent']={'status':safe(recent_tail.get('status')),'error':safe(recent_tail.get('error')),'settlements':counts(recent_tail.get('settlement_results')),'native_count':recent_tail.get('scans',{}).get('native',{}).get('count'),'errors':recent_tail.get('error_count')}\n                        j['settlements']=counts(p.get('settlement_results'))\n                    recent.append(j)\n                result['scheduler']=recent\n            conn.rollback()\n        result['status']='PASS'\n    except Exception as e:\n        result={'status':'BLOCKED','stage':stage,'error_class':type(e).__name__}\n    print('EFHC_SFX_DATA_AUDIT '+json.dumps(result,separators=(',',':')))\nmain()\n"
SHELL = "set -euo pipefail\numask 077\nscript_dir=/opt/efhc/current/scripts/release\nsource \"$script_dir/runtime.sh\"\nsource \"$script_dir/managed.sh\"\nprepare_release_home; active_release\n[[ \"$active_identity\" == \"$1\" && \"$active_version\" == \"$2\" ]] || { printf 'AUDIT_PIN_MISMATCH\\n'; exit 0; }\nuse_project existing; use_managed_env; managed_env=\"$EFHC_ENV_FILE\"; check_private_file \"$managed_env\"\nroot=\"$active\"; cd -- \"$root\"; release_config \"$active_identity\"\nprintf 'AUDIT_COMPOSE_READY\\n'\n\"${compose[@]}\" exec -T backend python -c \"$3\"\n"
REMOTE = r'''
import json, os, subprocess
p = subprocess.run(['/bin/bash','-c',SHELL_CODE,'efhc-data-audit',SOURCE_NEW,VERSION_NEW,PROBE_CODE], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=90,env={'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':'/root','LANG':'C.UTF-8'},close_fds=True)
lines=p.stdout.decode('utf-8').splitlines()
for line in lines:
 if line.startswith('EFHC_SFX_DATA_AUDIT '):
  print(line.split(' ',1)[1]); break
else:
 print(json.dumps({'status':'BLOCKED','stage':'runtime_pin' if 'AUDIT_PIN_MISMATCH' in lines else 'compose_ready' if 'AUDIT_COMPOSE_READY' in lines else 'compose_guard'}))
'''
def start(control):
    def watch():
        try:
            transport=prior.transport_for(control)
            script='SOURCE_NEW='+repr(SOURCE_101)+'\nVERSION_NEW='+repr(VERSION_101)+'\nSHELL_CODE='+repr(SHELL)+'\nPROBE_CODE='+repr(PROBE)+'\n'+REMOTE
            data=json.loads(transport.call(recovery.fixed_command(script),b'',110))
            if not isinstance(data,dict) or data.get('status') not in {'PASS','BLOCKED'}: raise ValueError('status')
            if set(data)-{'status','stage','error_class','order','inbox','credit','scheduler'}: raise ValueError('fields')
            recovery.publish('BRIDGE_SHOP_SHORT_READONLY',data)
        except Exception: print('BRIDGE_SHOP_SHORT_READONLY_UNKNOWN',flush=True)
    threading.Thread(target=watch,daemon=True).start()
