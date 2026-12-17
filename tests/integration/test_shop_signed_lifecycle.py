"""Signed handoff -> dormant HTTP routes -> real PostgreSQL -> native watcher.

Only the isolated test application mounts dormant routes. Wallet identity and
incoming chain events are synthetic; no blockchain request or signature occurs.
"""
import importlib.util
import os
from pathlib import Path
_guard_path = Path(__file__).resolve().parents[2] / "scripts/ci/run_shop_native.py"
_guard_spec = importlib.util.spec_from_file_location("shop_database_guard", _guard_path)
_guard = importlib.util.module_from_spec(_guard_spec)
_guard_spec.loader.exec_module(_guard)
_guard.check_database_environment(os.environ)

import asyncio,json,uuid,time,hashlib
from decimal import Decimal
from urllib.parse import urlparse,parse_qs
import pytest
from app.core import database_core,security_core
from app.routes import hub_routes, hub_shop_http_boundary
from app.services import watcher_service as watcher
from app.services.shop_service import list_orders_for_owner
from functools import partial
from types import SimpleNamespace
from fastapi import FastAPI,Header
from httpx import ASGITransport,AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from app.routes import shop_prepayment_routes as api
from app.services import shop_service,wallets_service
from app.services.shop_prepayment import Checkout
from app.services.shop_prepayment_store import PostgresCheckoutStore,_resolve_type
from app.services.shop_prepayment_external_pay import pay_external,CanonicalExternalPay
from app.identity.financial_write_owner import resolve_and_lock_financial_write_owner


@pytest.mark.asyncio
@pytest.mark.parametrize("kind",["NFT_VIP","NFT_VIP_NUMBER"])
@pytest.mark.parametrize("asset",["TON","USDT"])
async def test_signed_shop_lifecycle(db_clean,integration_session_factory,monkeypatch,kind,asset):
 factory=integration_session_factory
 async def wallets(db,*,global_id):return [SimpleNamespace(wallet_address='0:'+'22'*32,is_primary=True,is_active=True,proof_verified=True)]
 monkeypatch.setattr(wallets_service,"list_wallets",wallets)
 monkeypatch.setattr(shop_service.settings,'TON_MAIN_WALLET','0:'+'11'*32)
 monkeypatch.setattr(database_core,'new_session',factory)
 monkeypatch.setattr(security_core,'_get_secret_key',lambda:'synthetic-signing-secret-for-isolated-tests-only')
 monkeypatch.setattr(hub_shop_http_boundary,'_handoff_base_url',lambda:'https://shop-fixture.invalid/efhc/browser-shop/')
 monkeypatch.setattr(watcher,'TON_MAIN_WALLET','0:'+'11'*32)
 from app.domain.finance.ton_assets import USDT_JETTON_MASTER_ADDRESS
 store=PostgresCheckoutStore(factory,resolve_and_lock_financial_write_owner,text,_resolve_type)
 app=FastAPI();app.include_router(api.router,prefix='/api')
 app.dependency_overrides[api.get_checkout]=lambda:Checkout(store)
 app.dependency_overrides[api.get_external_pay]=lambda:partial(pay_external,store=store,ops=CanonicalExternalPay())
 async with AsyncClient(transport=ASGITransport(app=app),base_url="http://isolated") as client:
  uid=uuid.uuid4().hex;sku='FIXTURE_'+uid+('_7351' if kind=='NFT_VIP_NUMBER' else '_VIP')
  async with factory() as db:
   owners=[(await db.execute(text('INSERT INTO efhc_core.users(main_balance,bonus_balance) VALUES(100,10) RETURNING global_id'))).scalar_one() for _ in range(2)]
   await db.execute(text('INSERT INTO efhc_core.shop_items(sku,title,is_active,extra,created_at,updated_at) VALUES(:s,:s,TRUE,CAST(:e AS jsonb),NOW(),NOW())'),{'s':sku,'e':json.dumps(dict(item_type=kind,price_ton='2.00',price_usdt='3.00',pay_currencies=['TON','USDT'],status='live'))})
   await db.commit()
  signed=[]
  for oid in owners:
   handoff=await hub_routes.create_efhc_handoff(SimpleNamespace(global_id=oid))
   token=parse_qs(urlparse(handoff.redirect_url).fragment)['token'][0]
   signed.append({'X-EFHC-Handoff':token})
  headers,foreign=signed
  async def post(action,body,h=None):return await client.post('/api/shopfront/checkout-requests/'+action,json=body,headers=h or headers)
  body=dict(key=uid,sku=sku,method=asset,quantity=1)
  prep=await post('prepare',body);assert prep.status_code==200,prep.text
  review=prep.json();assert review['state']=='prepared'
  active=await post('prepare',{**body,'key':uid+'-other'});assert active.status_code==409,active.text
  assert (await post('status',{'key':uid},foreign)).json()=={'state':'not_seen'}
  stolen=await post('pay',{**body,'review_id':review['review_id']},foreign);assert stolen.status_code==409,stolen.text
  await post('cancel',body,foreign)
  assert (await post('status',{'key':uid})).json()==review
  assert (await post('cancel',body)).json()['state']=='canceled'
  body['key']=uid+'-renew'
  renewed=await post('prepare',body);assert renewed.status_code==200,renewed.text
  rid=renewed.json()['review_id']
  paid=await asyncio.wait_for(asyncio.gather(*[post('pay',{**body,'review_id':rid}) for _ in range(2)]),20)
  assert all(r.status_code==200 for r in paid),[(r.status_code,r.text) for r in paid]
  outputs=[r.json() for r in paid];issued=[r for r in outputs if 'payment' in r]
  assert len(issued)==1,outputs
  payment=issued[0]['payment']
  async with factory() as db:
   rows=(await db.execute(text('SELECT o.id,o.status,o.memo,o.global_id,o.extra,p.id as intent_id,p.payload,p.asset,p.status as intent_status FROM efhc_core.shop_orders o JOIN efhc_core.payment_intents p ON p.global_id=o.global_id AND p.idempotency_key=o.idempotency_key WHERE o.global_id=:owner AND o.idempotency_key=:key'),{'owner':owners[0],'key':body['key']})).mappings().all()
  assert len(rows)==1
  row=rows[0];assert row['status']==row['intent_status']=='PENDING'
  assert row['memo']==row['payload']==payment['memo'];assert row['asset']==asset
  assert payment['external_amount_atomic']==('2000000000' if asset=='TON' else '3000000')
  if kind=='NFT_VIP_NUMBER':
   assert '7351' in json.dumps(row['extra'])
  assert (await post('cancel',body)).status_code==409
  assert 'payment' not in (await post('pay',{**body,'review_id':rid})).json()
  def event(age,suffix):
   return watcher.IncomingTx(tx_hash=hashlib.sha256((uid+suffix).encode()).hexdigest(),from_address='0:'+'22'*32,to_address='0:'+'11'*32,amount=Decimal('2' if asset=='TON' else '3'),memo=payment['memo'] if asset=='TON' else 'JETTON_TRANSFER|FORWARD_PAYLOAD='+payment['memo'],utime=int(time.time())-age,asset='TON' if asset=='TON' else 'JETTON',jetton_master='' if asset=='TON' else USDT_JETTON_MASTER_ADDRESS,amount_asset=Decimal('3000000') if asset=='USDT' else Decimal('0'))
  async with factory() as db:
   late=await watcher.process_incoming_tx(db,event(11*86400,'late'))
   await db.commit()
  assert late==watcher.STATUS_EXPIRED_NO_CREDIT
  # A normal rejection after a successful claim must not commit that claim.
  from app.crud import payment_reconciliation_crud as reconciliation_crud
  rejected=event(0,'rejected-paid-update')
  original_mark_paid=reconciliation_crud.mark_shop_order_paid
  async def reject_paid_update(db,params):
   assert (await db.execute(text('SELECT count(*) FROM efhc_core.tx_hash_locks WHERE tx_hash=:hash'),{'hash':rejected.tx_hash})).scalar_one()==1
   return await db.execute(text('SELECT type AS order_type,status AS order_status,quantity_efhc FROM efhc_core.shop_orders WHERE FALSE'))
  monkeypatch.setattr(reconciliation_crud,'mark_shop_order_paid',reject_paid_update)
  async with factory() as db:
   assert await watcher.process_incoming_tx(db,rejected)==watcher.STATUS_PENDING_MANUAL
   await db.commit()
  async with factory() as db:
   rejected_states=(await db.execute(text('SELECT o.status,p.status,o.payment_error_log,o.tx_hash,o.extra FROM efhc_core.shop_orders o JOIN efhc_core.payment_intents p ON p.global_id=o.global_id AND p.idempotency_key=o.idempotency_key WHERE o.id=:id'),{'id':row['id']})).one()
   assert tuple(rejected_states[:3])==('PENDING','PENDING','ORDER_UPDATE_NOT_APPLIED')
   assert rejected_states[3] is None
   assert rejected_states[4]==row['extra']
   assert (await db.execute(text('SELECT count(*) FROM efhc_core.tx_hash_locks WHERE tx_hash=:hash'),{'hash':rejected.tx_hash})).scalar_one()==0
   assert tuple((await db.execute(text('SELECT status,last_error FROM efhc_core.ton_inbox_logs WHERE tx_hash=:hash'),{'hash':rejected.tx_hash})).one())==(watcher.STATUS_PENDING_MANUAL,'ORDER_UPDATE_NOT_APPLIED')
  monkeypatch.setattr(reconciliation_crud,'mark_shop_order_paid',original_mark_paid)
  current=event(0,'current')
  # An injected final-inbox failure must roll back intent, order and global claim.
  original_upsert=watcher._ton_log_upsert
  async def fail_final(*args,**kwargs):
   if kwargs.get('status')==watcher.STATUS_PENDING_MANUAL and kwargs.get('note') is None:
    raise RuntimeError('synthetic final inbox failure')
   return await original_upsert(*args,**kwargs)
  monkeypatch.setattr(watcher,'_ton_log_upsert',fail_final)
  async with factory() as db:
   with pytest.raises(RuntimeError,match='synthetic final inbox failure'):
    await watcher.process_incoming_tx(db,current)
   await db.rollback()
  async with factory() as db:
   rollback_states=(await db.execute(text('SELECT o.status,p.status FROM efhc_core.shop_orders o JOIN efhc_core.payment_intents p ON p.global_id=o.global_id AND p.idempotency_key=o.idempotency_key WHERE o.id=:id'),{'id':row['id']})).one()
   assert tuple(rollback_states)==('PENDING','PENDING')
   assert (await db.execute(text('SELECT count(*) FROM efhc_core.tx_hash_locks WHERE tx_hash=:hash'),{'hash':current.tx_hash})).scalar_one()==0
   assert (await db.execute(text('SELECT count(*) FROM efhc_core.ton_inbox_logs WHERE tx_hash=:hash'),{'hash':current.tx_hash})).scalar_one()==0
  monkeypatch.setattr(watcher,'_ton_log_upsert',original_upsert)
  ready = asyncio.Event()

  async def simultaneous_delivery():
   async with factory() as db:
    await ready.wait()
    result = await watcher.process_incoming_tx(db,current)
    await db.commit()
    return result

  attempts = [asyncio.create_task(simultaneous_delivery()) for _ in range(12)]
  await asyncio.sleep(0)
  ready.set()
  await asyncio.wait_for(asyncio.gather(*attempts), 25)
  async with factory() as db:
   before=(await db.execute(text('SELECT status,tx_hash,extra FROM efhc_core.shop_orders WHERE id=:id'),{'id':row['id']})).one()
   claims=(await db.execute(text('SELECT count(*) FROM efhc_core.tx_hash_locks WHERE tx_hash=:hash'),{'hash':current.tx_hash})).scalar_one()
  assert before[0]=='PAID_PENDING_MANUAL'
  assert before[1]==current.tx_hash
  assert claims==1
  async with factory() as db:
   await watcher.process_incoming_tx(db,current)
   await db.commit()
  async with factory() as db:
   after=(await db.execute(text('SELECT status,tx_hash,extra FROM efhc_core.shop_orders WHERE id=:id'),{'id':row['id']})).one()
   history=await list_orders_for_owner(db,global_id=owners[0],paid_only=True)
  assert before==after
  assert sum(int(order.id)==row['id'] for order in history)==1
  assert (await post('status',{'key':body['key']})).json()['state']=='paid'
  assert (await post('cancel',body)).status_code==409


@pytest.mark.asyncio
async def test_shop_expiry_batch_contention(db_clean, integration_session_factory):
    from app.crud.payment_intents_crud import expire_shop_intents

    factory = integration_session_factory
    key = "stress-r137-" + uuid.uuid4().hex
    async with factory() as db:
        owner = (await db.execute(text(
            "INSERT INTO efhc_core.users DEFAULT VALUES RETURNING global_id"
        ))).scalar_one()
        await db.execute(text("""
            INSERT INTO efhc_core.payment_intents
                (global_id,purpose,asset,amount_asset_d8,efhc_amount_d8,status,
                 idempotency_key,payload,to_address,created_at,expires_at,updated_at)
            SELECT :owner,'shop_external','TON',2,0,'PENDING',
                   :key || '-' || n, :key || '-' || n, 'isolated-synthetic-recipient',
                   NOW() - make_interval(mins => CASE WHEN n<=320 THEN 46 ELSE 30 END),
                   NOW() - make_interval(mins => CASE WHEN n<=320 THEN 31 ELSE 15 END),
                   NOW()
            FROM generate_series(1,440) AS series(n)
        """), {"owner": owner, "key": key})
        await db.commit()

    go = asyncio.Event()

    async def worker():
        async with factory() as db:
            await go.wait()
            count = await expire_shop_intents(db)
            await db.commit()
            return count

    started = time.perf_counter()
    tasks = [asyncio.create_task(worker()) for _ in range(4)]
    await asyncio.sleep(0)
    go.set()
    counts = await asyncio.wait_for(asyncio.gather(*tasks), 20)
    # SKIP LOCKED permits any distribution across workers; the total and DB state are invariant.
    assert sum(counts) == 320 and all(0 <= count <= 100 for count in counts)
    spent = time.perf_counter() - started

    async with factory() as db:
        result = (await db.execute(text("""
            SELECT count(*) FILTER (WHERE status='EXPIRED'),
                   count(*) FILTER (WHERE status='PENDING'),
                   count(*) FILTER (WHERE external_tx_hash IS NOT NULL)
            FROM efhc_core.payment_intents WHERE global_id=:owner
        """), {"owner": owner})).one()
        assert tuple(result) == (320, 120, 0)
        assert await expire_shop_intents(db) == 0
    print(f"R137 synthetic expiry burst: 4 workers; 320 expired; 120 preserved; {spent:.3f}s")
