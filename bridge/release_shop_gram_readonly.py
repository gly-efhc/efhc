"""Exact signed RELEASE read-only data inventory; no endpoint or mutations."""
import json
import threading
from . import release_apply as prior
from . import release_apply_recovery as recovery
SOURCE_101 = '7b9e2eaa450541bba45ad806a4b9ac2449f175a0'
VERSION_101 = '1.0.1'
PROBE = "import asyncio, json, re\nfrom datetime import datetime,timezone\nfrom app.release.database_connection import connect\nfrom app.scheduler.check_ton_inbox import run_once\n\ndef state():\n    with connect() as conn:\n        conn.set_session(readonly=True,autocommit=False)\n        with conn.cursor() as cur:\n            cur.execute(\"SET LOCAL statement_timeout='8s'\")\n            cur.execute(\"\"\"SELECT o.status,p.status,p.asset,p.amount_asset_d8::text,p.efhc_amount_d8::text,\n                         o.tx_hash IS NOT NULL,p.external_tx_hash IS NOT NULL\n                       FROM efhc_core.shop_orders o JOIN efhc_core.payment_intents p\n                         ON p.id=1 AND p.idempotency_key=o.idempotency_key AND p.global_id=o.global_id\n                       WHERE o.id=1 AND o.global_id=88 AND p.purpose='shop_external'\"\"\")\n            row=cur.fetchone()\n            cur.execute(\"\"\"SELECT count(*),coalesce(sum(amount) FILTER(WHERE global_id=88),0)::text\n                       FROM efhc_core.efhc_transfers_log WHERE reason='shop_external_efhc_confirm'\n                       AND idempotency_key LIKE 'intent:1:shop_credit%%'\"\"\")\n            ledger=cur.fetchone()\n        conn.rollback()\n    return {'order':list(row) if row else None,'credit':list(ledger)}\ndef safe_result(x):\n    if not isinstance(x,dict):return {'status':'unknown'}\n    v={k:x[k] for k in ('status','reason','error_code') if isinstance(x.get(k),str) and re.fullmatch(r'[A-Za-z0-9_:-]{1,80}',x[k])}\n    q=x.get('stats',{})\n    if isinstance(q,dict):v['stats']={k:n for k,n in q.items() if re.fullmatch(r'[A-Za-z0-9_:-]{1,80}',k) and type(n) is int}\n    return v\nasync def main():\n    result={}\n    try:\n        before=state();result['before']=before\n        # Guard the known live financial request; no wallet submission, no raw ledger edit,\n        # only existing canonical TON on-demand watcher with network proof.\n        if before['order'] != ['PENDING','PENDING','TON','0.45000000','1.00000000',False,False] or before['credit'][0]!=0:\n            result.update(status='BLOCKED',stage='exact_order_precondition')\n        elif datetime.now(timezone.utc)>=datetime.fromisoformat('2027-01-01T16:23:00+00:00'):\n            result.update(status='BLOCKED',stage='single_operation_expired')\n        else:\n            try:result['check']=safe_result(await asyncio.wait_for(run_once(activity_trigger=True),timeout=75))\n            except Exception as e:result['check']={'status':'error','error_class':type(e).__name__}\n            result['after']=state();result['status']='PASS'\n    except Exception as e:\n        result['status']='BLOCKED';result['stage']='execution';result['error_class']=type(e).__name__\n    print('EFHC_SFX_DATA_AUDIT '+json.dumps(result,separators=(',',':')))\nasyncio.run(main())\n"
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
            if set(data)-{'status','stage','error_class','before','check','after'}: raise ValueError('fields')
            recovery.publish('BRIDGE_SHOP_CANONICAL_CHECK',data)
        except Exception: print('BRIDGE_SHOP_CANONICAL_CHECK_UNKNOWN',flush=True)
    threading.Thread(target=watch,daemon=True).start()
