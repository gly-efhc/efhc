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
from datetime import timedelta
from urllib.parse import urlparse,parse_qs
import pytest
from app.core import database_core,security_core
from app.routes import hub_routes, hub_shop_http_boundary, shopfront_routes
from app.identity import shopfront_session
from app.identity.auth_runtime_services import AuthSessionService
from app.identity.financial_owner import FinancialReadOwner
from app.identity.types import global_id_from_database
from app.models.identity_models import UserIdentity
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
 async def wallets(db,*,global_id):
  return [
   SimpleNamespace(
    id=1,wallet_address="0:"+"22"*32,wallet_app=None,
    is_primary=True,is_active=True,proof_verified=True,
    created_at="2026-01-01T00:00:00Z",
   ),
   SimpleNamespace(
    id=2,wallet_address="0:"+"55"*32,wallet_app=None,
    is_primary=False,is_active=True,proof_verified=True,
    created_at="2026-01-01T00:00:00Z",
   ),
   SimpleNamespace(
    id=3,wallet_address="0:"+"66"*32,wallet_app=None,
    is_primary=False,is_active=True,proof_verified=False,
    created_at="2026-01-01T00:00:00Z",
   ),
  ]
 monkeypatch.setattr(wallets_service,"list_wallets",wallets)
 monkeypatch.setattr(shop_service.settings,'TON_MAIN_WALLET','0:'+'11'*32)
 monkeypatch.setattr(database_core,'new_session',factory)
 monkeypatch.setattr(shopfront_session,'new_session',factory)
 monkeypatch.setattr(shopfront_session,'get_session_factory',lambda:factory)
 monkeypatch.setattr(hub_shop_http_boundary,'new_session',factory)
 monkeypatch.setattr(shopfront_routes,'new_session',factory)
 from app.services import hub_shop_write_service
 monkeypatch.setattr(hub_shop_write_service,'new_session',factory)
 monkeypatch.setattr(security_core,'_get_secret_key',lambda:'synthetic-signing-secret-for-isolated-tests-only')
 shop_origin='https://shop-fixture.invalid'
 monkeypatch.setenv('HUB_EFHC_BUY_URL','')
 monkeypatch.setenv('FRONTEND_URL',shop_origin+'/efhc/')
 monkeypatch.setattr(watcher,'TON_MAIN_WALLET','0:'+'11'*32)
 from app.domain.finance.ton_assets import USDT_JETTON_MASTER_ADDRESS
 store=PostgresCheckoutStore(factory,resolve_and_lock_financial_write_owner,text,_resolve_type)
 app=FastAPI();app.include_router(shopfront_routes.router,prefix='/api')
 # Only this isolated application mounts the deliberately dormant checkout
 # router. The active scoped capability never authorizes those endpoints.
 app.include_router(api.router,prefix='/api')
 app.dependency_overrides[api.get_checkout]=lambda:Checkout(store)
 app.dependency_overrides[api.get_external_pay]=lambda:partial(pay_external,store=store,ops=CanonicalExternalPay())
 async with AsyncClient(transport=ASGITransport(app=app),base_url="http://isolated") as client:
  uid=uuid.uuid4().hex;sku='EFHC_VIP_NFT_ANY_NUMBER_7351' if kind=='NFT_VIP_NUMBER' else 'EFHC_VIP_NFT_ANY'
  async with factory() as db:
   owners=[(await db.execute(text('INSERT INTO efhc_core.users(main_balance,bonus_balance) VALUES(100,10) RETURNING global_id'))).scalar_one() for _ in range(2)]
   # Real completed-withdrawal history for one scoped owner must not break Shop identity.
   withdrawn_id=(await db.execute(text("""INSERT INTO efhc_core.withdraw_requests
       (global_id, amount, status, idempotency_key, hold_done, refund_done, external_address,
        processed_at, created_at, updated_at)
       VALUES (:gid, 10, 'CANCELED', :key, TRUE, TRUE, :recipient, NOW(), NOW(), NOW())
       RETURNING id"""), {"gid":owners[0],"key":uid+"-withdraw-history","recipient":"0:"+"22"*32})).scalar_one()
   identities=[]
   from app.lib.time import utcnow
   for index,oid in enumerate(owners):
    identity=UserIdentity(global_id=oid,provider='telegram',provider_subject=str(900000000+index),status='active',is_primary=True,is_verified=True,verified_at=utcnow())
    db.add(identity);await db.flush();identities.append(identity.id)
   await db.execute(text('INSERT INTO efhc_core.shop_items(sku,title,is_active,extra,created_at,updated_at) VALUES(:s,:s,TRUE,CAST(:e AS jsonb),NOW(),NOW())'),{'s':sku,'e':json.dumps(dict(item_type=kind,price_ton='2.00',price_usdt='3.00',pay_currencies=['TON','USDT'],status='live'))})
   if kind=='NFT_VIP_NUMBER':
    await db.execute(text('INSERT INTO efhc_core.shop_items(sku,title,is_active,extra,created_at,updated_at) VALUES(:s,:s,TRUE,CAST(:e AS jsonb),NOW(),NOW())'),{'s':'EFHC_VIP_NFT_ANY','e':json.dumps(dict(item_type='NFT_VIP',price_ton='2.00',price_usdt='3.00',pay_currencies=['TON','USDT'],status='live'))})
    await db.execute(text('INSERT INTO efhc_core.shop_items(sku,title,is_active,extra,created_at,updated_at) VALUES(:s,:s,TRUE,CAST(:e AS jsonb),NOW(),NOW())'),{'s':'EFHC_VIP_NFT_ANY_SELECTED_PRICE','e':json.dumps(dict(item_type='NFT_VIP_SELECTED_PRICE',price_ton='2.00',price_usdt='3.00',pay_currencies=['TON','USDT'],status='live'))})
    from app.crud import vip_number_inventory_crud as inventory
    nft_address='0:'+'71'*32
    observation=json.dumps({"kind":"observation_only","items":1})
    await db.execute(text("""INSERT INTO efhc_core.vip_nft_owners
        (nft_address,nft_index,wallet_address,on_sale,source,tx_lt,observed_at)
        VALUES(:nft,7351,:wallet,FALSE,'snapshot',7,NOW())"""),
        {"nft":nft_address,"wallet":inventory.CUSTODY_WALLET})
    await db.execute(text("""INSERT INTO efhc_core.app_settings (key,value)
        VALUES(:key,:value) ON CONFLICT(key) DO UPDATE
        SET value=EXCLUDED.value,updated_at=NOW()"""),
        {"key":inventory.OBSERVATION_KEY,"value":observation})
    await inventory.publish_stock(
        db,observation=observation,stock={"7351":nft_address},occupied=set())

   await db.commit()
  signed=[]
  scoped=[]
  sessions=AuthSessionService(factory)
  for oid,identity_id in zip(owners,identities):
   gid=global_id_from_database(oid)
   issued_native=await sessions.issue(global_id=gid,identity_id=identity_id,ttl=timedelta(minutes=30))
   context=await sessions.authenticate(issued_native.token)
   assert context.global_id==gid
   handoff=await hub_routes.create_efhc_handoff(FinancialReadOwner(global_id=oid,provider_tg_id=None),context)
   assert urlparse(handoff.redirect_url).path=='/efhc/shop/'
   token=parse_qs(urlparse(handoff.redirect_url).fragment)['token'][0]
   grant={'X-EFHC-Handoff':token,'Origin':shop_origin}
   assert (await client.get('/api/shopfront/bootstrap',headers=grant)).status_code==401
   assert (await client.post('/api/shopfront/session/exchange',headers={**grant,'Origin':'https://wrong-origin.invalid'})).status_code==401
   exchange=await client.post('/api/shopfront/session/exchange',headers=grant)
   assert exchange.status_code==200,exchange.text
   assert exchange.json()['global_id']==str(gid)
   assert (await client.post('/api/shopfront/session/exchange',headers=grant)).status_code==401
   scope_headers={'X-EFHC-Handoff':exchange.json()['token'],'Origin':shop_origin}
   bootstrap=await client.get('/api/shopfront/bootstrap',headers=scope_headers)
   assert bootstrap.status_code==200,bootstrap.text
   assert bootstrap.json()['global_id']==str(gid)
   assert bootstrap.json()['flow_truth']['browser_shop_path']=='/shop/'
   profile=await client.get('/api/shopfront/profile',headers=scope_headers)
   assert profile.status_code==200,profile.text
   assert profile.json()['global_id']==str(gid)
   assert profile.json()['main_balance']=='100.00000000'
   assert profile.json()['bonus_balance']=='10.00000000'
   if oid==owners[0]:
    assert str(profile.json()['latest_withdraw_request_id'])==str(withdrawn_id)
    outcome=profile.json()['latest_withdraw_outcome']
    assert str(outcome['request_id'])==str(withdrawn_id)
    assert outcome['global_id']==str(gid)
    assert outcome['outcome_kind']=='reject'
    assert outcome['comment']['text']
   else:
    assert profile.json()['latest_withdraw_outcome'] is None
   assert (await client.get('/api/shopfront/profile',headers={**scope_headers,'Origin':'https://wrong-origin.invalid'})).status_code==401
   verify_gateway=shopfront_session.shop_scope_gateway_allowed
   submitted="/api/shopfront/intent-submitted"
   scope_token=scope_headers["X-EFHC-Handoff"]
   assert verify_gateway("POST",submitted,scope_token,shop_origin)
   assert not verify_gateway("GET",submitted,scope_token,shop_origin)
   assert not verify_gateway("POST",submitted,scope_token,None)
   assert not verify_gateway("POST",submitted,scope_token,"https://wrong-origin.invalid")
   assert not verify_gateway("POST",submitted,token,shop_origin)
   assert not verify_gateway("POST",submitted,"invalid",shop_origin)
   assert not verify_gateway("POST",submitted+"/other",scope_token,shop_origin)
   scoped.append(scope_headers)
   # Preserve the original legacy signed-lifecycle coverage for the
   # isolated, unregistered prepayment router. These historical short-lived
   # tokens are not the one-time grant or the new production Shop scope.
   legacy=security_core.create_jwt_token('hub_efhc_handoff',expires_delta=timedelta(minutes=5),extra={'kind':'hub_efhc_handoff','aud':'efhc_buy_site','global_id':str(gid)})
   signed.append({'X-EFHC-Handoff':legacy})
  # Current production scoped HTTP path: selected VIP covers inventory,
  # both parameterized assets, exact owner status, and pre-sign abort.
  # No external transaction or wallet signature is dispatched.
  if kind=="NFT_VIP_NUMBER":
   request_key=uid+"-scoped"
   request_body={
    "token":scoped[0]["X-EFHC-Handoff"],"sku":sku,"quantity":1,
    "pay_method":asset,"client_nonce":request_key,
    "payer_wallet":"0:"+"33"*32,"delivery_wallet":"0:"+"55"*32,
   }
   request_headers={**scoped[0],"Idempotency-Key":request_key}
   endpoint="/api/shopfront/create-intent"
   missing={k:v for k,v in request_body.items() if k!="payer_wallet"}
   assert (await client.post(
    endpoint,json=missing,headers=request_headers
   )).status_code==422
   assert (await client.post(
    endpoint,json={**request_body,"payer_wallet":"invalid"},
    headers=request_headers
   )).status_code==422
   assert (await client.post(
    endpoint,json={**request_body,"delivery_wallet":"0:"+"44"*32},
    headers=request_headers
   )).status_code==409
   assert (await client.post(
    endpoint,json={**request_body,"delivery_wallet":"0:"+"66"*32},
    headers=request_headers
   )).status_code==409
   actual=await client.post("/api/shopfront/create-intent",json=request_body,headers=request_headers)
   assert actual.status_code==200,actual.text
   envelope=actual.json()
   actual_intent=envelope["intent_id"]
   actual_order=envelope["order_id"]
   assert envelope["global_id"]==str(global_id_from_database(owners[0]))
   from app.lib.ton_address import canonicalize_ton_address
   assert canonicalize_ton_address(envelope["payer_wallet"])==(
    "0:"+"33"*32
   )
   assert canonicalize_ton_address(envelope["delivery_wallet"])==(
    "0:"+"55"*32
   )
   async with factory() as db:
    payer_delivery=(await db.execute(text(
     "SELECT global_id,extra->>\'payer_wallet_address\',"
     "extra->>\'delivery_wallet_address\' FROM "
     "efhc_core.shop_orders WHERE id=:oid"
    ),{"oid":int(actual_order)})).one()
    assert tuple(payer_delivery)==(
     owners[0],"0:"+"33"*32,"0:"+"55"*32
    )
   assert envelope["external_amount_atomic"]==("2000000000" if asset=="TON" else "3000000")
   replay=await client.post("/api/shopfront/create-intent",json=request_body,headers=request_headers)
   assert replay.status_code==409,replay.text
   params={"intent_id":actual_intent}
   pending=await client.get("/api/shopfront/intent-status",params=params,headers=scoped[0])
   assert pending.status_code==200,pending.text
   assert pending.json()["status"]=="PENDING"
   assert (await client.get("/api/shopfront/intent-status",params=params,headers=scoped[1])).status_code==404
   inventory=await client.get("/api/shopfront/catalog",headers=scoped[0])
   assert inventory.status_code==200,inventory.text
   assert sku not in {item["sku"] for item in inventory.json()["items"]}
   abort_payload={"intent_id":actual_intent,"wallet_outcome":"user_rejected" if asset=="TON" else "client_not_dispatched"}
   abort_headers={**scoped[0],"Idempotency-Key":uid+"-scoped-abort"}
   foreign_abort=await client.post("/api/shopfront/intent-abort",json=abort_payload,headers={**scoped[1],"Idempotency-Key":uid+"-foreign-abort"})
   assert foreign_abort.status_code==409,foreign_abort.text
   for _ in range(2):
    aborted=await client.post("/api/shopfront/intent-abort",json=abort_payload,headers=abort_headers)
    assert aborted.status_code==200,aborted.text
    assert aborted.json()["status"]=="CANCELED"
   canceled=await client.get("/api/shopfront/intent-status",params=params,headers=scoped[0])
   assert canceled.status_code==200,canceled.text
   assert canceled.json()["status"]=="CANCELED"
   # After cancel, the same nonce must not replace its saved delivery
   # address even if the owner's primary changes before replay.
   async def changed_primary(db,*,global_id):
    rows=await wallets(db,global_id=global_id)
    rows[0].wallet_address="0:"+"44"*32
    return rows
   monkeypatch.setattr(wallets_service,"list_wallets",changed_primary)
   changed=await client.post(
    endpoint,json={**request_body,"delivery_wallet":"0:"+"44"*32},
    headers=request_headers
   )
   assert changed.status_code==409,changed.text
   monkeypatch.setattr(wallets_service,"list_wallets",wallets)
   async with factory() as db:
    frozen_recipient=(await db.execute(text(
     "SELECT extra->>'delivery_wallet_address' FROM "
     "efhc_core.shop_orders WHERE id=:oid"
    ),{"oid":int(actual_order)})).scalar_one()
    assert frozen_recipient=="0:"+"55"*32
   restored=await client.get("/api/shopfront/catalog",headers=scoped[0])
   assert restored.status_code==200,restored.text
   assert sku in {item["sku"] for item in restored.json()["items"]}
   async with factory() as db:
    unpaid=(await db.execute(text(
     "SELECT o.status,p.status,o.tx_hash,o.paid_at,p.external_tx_hash FROM efhc_core.shop_orders o "
     "JOIN efhc_core.payment_intents p ON p.global_id=o.global_id AND p.idempotency_key=o.idempotency_key "
     "WHERE o.id=:oid AND p.id=:iid AND o.global_id=:owner"
    ),{"oid":int(actual_order),"iid":int(actual_intent),"owner":owners[0]})).one()
    assert tuple(unpaid)==("CANCELED","CANCELED",None,None,None)
    assert (await db.execute(text("SELECT count(*) FROM efhc_core.efhc_transfers_log"))).scalar_one()==0
    assert tuple((await db.execute(text(
     "SELECT main_balance,bonus_balance FROM efhc_core.users WHERE global_id=:owner"
    ),{"owner":owners[0]})).one())==(Decimal("100"),Decimal("10"))
  headers,foreign=signed
  async def post(action,body,h=None):return await client.post('/api/shopfront/checkout-requests/'+action,json=body,headers=h or headers)
  body=dict(key=uid,sku=sku,method=asset,quantity=1)
  assert (await post('prepare',body,scoped[0])).status_code==401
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
  async with factory() as db:
   await watcher.process_incoming_tx(db,current)
   await db.commit()
  async with factory() as db:
   before=(await db.execute(text('SELECT status,tx_hash,extra FROM efhc_core.shop_orders WHERE id=:id'),{'id':row['id']})).one()
   claims=(await db.execute(text('SELECT count(*) FROM efhc_core.tx_hash_locks WHERE tx_hash=:hash'),{'hash':current.tx_hash})).scalar_one()
  from app.crud.admin.admin_vip_nft_crud import has_nft_order_payment_proof
  async with factory() as db:
   assert await has_nft_order_payment_proof(db, int(row['id']))
  assert before[0]=='PAID_PENDING_MANUAL'
  assert before[1]==current.tx_hash
  assert claims==1
  from app.services.hub_shop_write_service import recover_unpaid_shop_intent
  async with factory() as db:
   assert not await recover_unpaid_shop_intent(
    db,global_id=str(global_id_from_database(owners[0])),
    intent_id=row["intent_id"],wallet_outcome="user_rejected",
   )
   await db.rollback()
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
async def test_scoped_shop_insufficient_efhc_is_proven_unpaid(
    db_clean, integration_session_factory, monkeypatch,
):
    """A known balance rejection rolls back all money, order and inventory writes."""
    from app.core.errors_core import setup_exception_handlers
    from app.lib.time import utcnow

    factory = integration_session_factory

    async def wallets(db, *, global_id):
        return [SimpleNamespace(
            id=1, wallet_address="0:" + "22" * 32, wallet_app=None,
            is_primary=True, is_active=True, proof_verified=True,
            created_at="2026-01-01T00:00:00Z",
        ), SimpleNamespace(
            id=2, wallet_address="0:" + "55" * 32, wallet_app=None,
            is_primary=False, is_active=True, proof_verified=True,
            created_at="2026-01-01T00:00:00Z",
        )]

    monkeypatch.setattr(wallets_service, "list_wallets", wallets)
    monkeypatch.setattr(database_core, "new_session", factory)
    monkeypatch.setattr(shopfront_session, "new_session", factory)
    monkeypatch.setattr(shopfront_session, "get_session_factory", lambda: factory)
    monkeypatch.setattr(hub_shop_http_boundary, "new_session", factory)
    monkeypatch.setattr(shopfront_routes, "new_session", factory)
    monkeypatch.setattr(security_core, "_get_secret_key", lambda: "synthetic-signing-secret-for-isolated-tests-only")
    origin = "https://shop-fixture.invalid"
    monkeypatch.setenv("HUB_EFHC_BUY_URL", "")
    monkeypatch.setenv("FRONTEND_URL", origin + "/efhc/")
    sku = "EFHC_VIP_NFT_ANY"
    async with factory() as db:
        owner = (await db.execute(text(
            "INSERT INTO efhc_core.users(main_balance,bonus_balance) "
            "VALUES(1,2) RETURNING global_id"
        ))).scalar_one()
        identity = UserIdentity(
            global_id=owner, provider="telegram", provider_subject="900000000",
            status="active", is_primary=True, is_verified=True, verified_at=utcnow(),
        )
        db.add(identity)
        await db.flush()
        identity_id = identity.id
        await db.execute(text(
            "INSERT INTO efhc_core.bank_balance(key,balance) VALUES ('EFHC_MAIN',1000)"
        ))
        await db.execute(text(
            "INSERT INTO efhc_core.shop_items(sku,title,is_active,extra,created_at,updated_at) "
            "VALUES(:sku,:sku,TRUE,CAST(:extra AS jsonb),NOW(),NOW())"
        ), {"sku": sku, "extra": json.dumps({
            "item_type": "NFT_VIP", "price_efhc": "100.00000000",
            "pay_currencies": ["EFHC"], "status": "live",
        })})
        await db.commit()

    async def snapshot():
        async with factory() as db:
            balances = tuple((await db.execute(text(
                "SELECT main_balance,bonus_balance FROM efhc_core.users WHERE global_id=:owner"
            ), {"owner": owner})).one())
            bank = [tuple(row) for row in (await db.execute(text(
                "SELECT key,balance FROM efhc_core.bank_balance ORDER BY key"
            ))).all()]
            ledger_count = (await db.execute(text(
                "SELECT count(*) FROM efhc_core.efhc_transfers_log"
            ))).scalar_one()
            order_count = (await db.execute(text(
                "SELECT count(*) FROM efhc_core.shop_orders WHERE global_id=:owner"
            ), {"owner": owner})).scalar_one()
            inventory = (await db.execute(text(
                "SELECT extra FROM efhc_core.shop_items WHERE sku=:sku"
            ), {"sku": sku})).scalar_one()
        return balances, bank, ledger_count, order_count, inventory

    before = await snapshot()
    assert before[0] == (Decimal("1"), Decimal("2"))
    assert before[2:4] == (0, 0)
    sessions = AuthSessionService(factory)
    native = await sessions.issue(
        global_id=global_id_from_database(owner), identity_id=identity_id,
        ttl=timedelta(minutes=30),
    )
    context = await sessions.authenticate(native.token)
    handoff = await hub_routes.create_efhc_handoff(
        FinancialReadOwner(global_id=owner, provider_tg_id=None), context
    )
    grant = parse_qs(urlparse(handoff.redirect_url).fragment)["token"][0]
    app = FastAPI()
    setup_exception_handlers(app)
    app.include_router(shopfront_routes.router, prefix="/api")
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://isolated",
    ) as client:
        exchange = await client.post("/api/shopfront/session/exchange", headers={
            "X-EFHC-Handoff": grant, "Origin": origin,
        })
        assert exchange.status_code == 200, exchange.text
        headers = {
            "X-EFHC-Handoff": exchange.json()["token"], "Origin": origin,
            "Idempotency-Key": uuid.uuid4().hex,
        }
        denied = await client.post(
            "/api/shopfront/purchase-efhc", headers=headers,
            json={"sku": sku, "quantity": 1,
                  "delivery_wallet": "0:" + "66" * 32},
        )
        assert denied.status_code == 409, denied.text
        assert await snapshot() == before
        for _ in range(2):
            response = await client.post("/api/shopfront/purchase-efhc", headers=headers, json={
                "sku": sku, "quantity": 1,
                "delivery_wallet": "0:" + "55" * 32,
            })
            assert response.status_code == 422, response.text
            assert response.json()["error"] == "insufficient_efhc_balance"
            assert await snapshot() == before


        # Synthetic funding only: qualify the actual selected recipient
        # and immutable repeat without touching any live balances.
        async with factory() as db:
            await db.execute(text(
                "UPDATE efhc_core.users SET main_balance=500 "
                "WHERE global_id=:owner"
            ), {"owner": owner})
            await db.commit()
        fresh_headers = {
            **headers, "Idempotency-Key": uuid.uuid4().hex,
        }
        chosen = {
            "sku": sku, "quantity": 1,
            "delivery_wallet": "0:" + "55" * 32,
        }
        purchase_url = "/api/shopfront/purchase-efhc"
        paid = await client.post(
            purchase_url, headers=fresh_headers, json=chosen,
        )
        assert paid.status_code == 200, paid.text
        from app.lib.ton_address import canonicalize_ton_address
        assert canonicalize_ton_address(
            paid.json()["delivery_wallet"]
        ) == chosen["delivery_wallet"]
        after_paid = await snapshot()
        repeated = await client.post(
            purchase_url, headers=fresh_headers, json=chosen,
        )
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["order_id"] == paid.json()["order_id"]
        assert await snapshot() == after_paid
        changed = await client.post(
            purchase_url, headers=fresh_headers,
            json={**chosen, "delivery_wallet": "0:" + "22" * 32},
        )
        assert changed.status_code == 409, changed.text
        assert await snapshot() == after_paid
        async with factory() as db:
            stored = (await db.execute(text(
                "SELECT extra->>'delivery_wallet_address' FROM "
                "efhc_core.shop_orders WHERE id=:id"
            ), {"id": int(paid.json()["order_id"])})).scalar_one()
        assert stored == chosen["delivery_wallet"]


@pytest.mark.asyncio
@pytest.mark.parametrize("asset", ["TON", "USDT"])
@pytest.mark.parametrize("scheduled_recovery", [False, True, "test"])
async def test_signed_package_without_wallet_binding(
    db_clean, integration_session_factory, monkeypatch, asset,
    scheduled_recovery,
):
    factory = integration_session_factory
    from app.services import hub_shop_write_service
    from app.lib.time import utcnow
    from app.lib.ton_address import canonicalize_ton_address

    monkeypatch.setattr(shop_service.settings, "TON_MAIN_WALLET",
                        "0:" + "11" * 32)
    monkeypatch.setattr(database_core, "new_session", factory)
    monkeypatch.setattr(shopfront_session, "new_session", factory)
    monkeypatch.setattr(shopfront_session, "get_session_factory",
                        lambda: factory)
    monkeypatch.setattr(hub_shop_http_boundary, "new_session", factory)
    monkeypatch.setattr(shopfront_routes, "new_session", factory)
    monkeypatch.setattr(hub_shop_write_service, "new_session", factory)
    monkeypatch.setattr(
        security_core, "_get_secret_key",
        lambda: "synthetic-signing-secret-for-isolated-tests-only",
    )
    origin = "https://shop-fixture.invalid"
    monkeypatch.setenv("HUB_EFHC_BUY_URL", "")
    monkeypatch.setenv("FRONTEND_URL", origin + "/efhc/")
    key = uuid.uuid4().hex
    sku = "EFHC_PACKAGE_10"
    async with factory() as db:
        owner = (await db.execute(text(
            "INSERT INTO efhc_core.users(main_balance,bonus_balance) "
            "VALUES(100,10) RETURNING global_id"
        ))).scalar_one()
        identity = UserIdentity(
            global_id=owner, provider="telegram",
            provider_subject="900000000", status="active",
            is_primary=True, is_verified=True, verified_at=utcnow(),
        )
        db.add(identity)
        await db.flush()
        identity_id = identity.id
        # Fixed packages derive live prices from the canonical custom rate.
        await db.execute(text(
            "INSERT INTO efhc_core.shop_items "
            "(sku,title,quantity_efhc,is_active,extra,created_at,"
            "updated_at) VALUES('EFHC_PACKAGE_CUSTOM','Rate',1,TRUE,"
            "CAST(:extra AS jsonb),NOW(),NOW())"
        ), {"extra": json.dumps({
            "item_type": "EFHC_PACKAGE", "price_ton": "0.20",
            "price_usdt": "0.30", "pay_currencies": ["TON", "USDT"],
            "status": "live",
        })})
        await db.execute(text(
            "INSERT INTO efhc_core.shop_items "
            "(sku,title,quantity_efhc,is_active,extra,created_at,"
            "updated_at) VALUES(:sku,:sku,10,TRUE,CAST(:extra AS jsonb),"
            "NOW(),NOW())"
        ), {"sku": sku, "extra": json.dumps({
            "item_type": "EFHC_PACKAGE", "price_ton": "2.00",
            "price_usdt": "3.00", "pay_currencies": ["TON", "USDT"],
            "status": "live",
        })})
        await db.commit()
    gid = global_id_from_database(owner)
    sessions = AuthSessionService(factory)
    native = await sessions.issue(
        global_id=gid, identity_id=identity_id, ttl=timedelta(minutes=30)
    )
    auth = await sessions.authenticate(native.token)
    handoff = await hub_routes.create_efhc_handoff(
        FinancialReadOwner(global_id=owner, provider_tg_id=None), auth
    )
    grant = parse_qs(urlparse(handoff.redirect_url).fragment)["token"][0]
    app = FastAPI()
    app.include_router(shopfront_routes.router, prefix="/api")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://isolated"
    ) as client:
        exchange = await client.post("/api/shopfront/session/exchange",
            headers={"X-EFHC-Handoff": grant, "Origin": origin})
        assert exchange.status_code == 200, exchange.text
        token = exchange.json()["token"]
        headers = {"X-EFHC-Handoff": token, "Origin": origin}
        bootstrap = await client.get("/api/shopfront/bootstrap",
                                     headers=headers)
        assert bootstrap.status_code == 200, bootstrap.text
        body = bootstrap.json()
        assert body["global_id"] == str(gid)
        assert body["wallets"] == [] and not body["wallet_linked"]
        assert not body["wallet_sync_required"]
        assert body["flow_truth"]["action_allowed"]
        assert not body["flow_truth"]["action_denied"]
        assert body["flow_truth"]["next_step"] == "create_intent"

        payer = "0:" + "33" * 32
        request = {"token": token, "sku": sku, "quantity": 1,
                   "pay_method": asset, "client_nonce": key,
                   "payer_wallet": payer, "delivery_wallet": None}
        actual = await client.post("/api/shopfront/create-intent",
            headers={**headers, "Idempotency-Key": key}, json=request)
        assert actual.status_code == 200, actual.text
        envelope = actual.json()
        assert envelope["global_id"] == str(gid)
        assert canonicalize_ton_address(envelope["payer_wallet"]) == payer
        assert envelope["delivery_wallet"] is None
        resumed = (await client.get("/api/shopfront/bootstrap",
                                    headers=headers)).json()
        assert resumed["flow_truth"]["next_step"] == "resume_intent"
        assert resumed["flow_truth"]["action_allowed"]
        assert resumed["wallets"] == []

        # The new hint is an owner-scoped read trigger, not payment
        # proof. A verified observation alone reaches the existing
        # settlement writer, even after provider cursor lag.
        from contextlib import asynccontextmanager
        from app.services import shop_submission_service as submission
        from app.services import ton_verification_dispatcher as dispatcher
        from app.integrations.ton_sdk_evidence import (
            NativeObservation, TransferObservation,
        )
        from app.integrations.ton_sdk_provider_pass import ProviderPass
        from app.integrations.ton_sdk_pagination import ProviderScan
        from app.contracts.ton_watcher_contract import TonAPIEvent
        from app.domain.finance.ton_assets import (
            USDT_JETTON_MASTER_ADDRESS,
        )

        monkeypatch.setattr(submission, "db_session", factory)
        monkeypatch.setattr(dispatcher, "db_session", factory)
        # CI get_settings deliberately returns a new instance per call.
        # Reuse the same isolated receiver configuration as Shop creation.
        monkeypatch.setattr(submission, "get_settings",
                            lambda: shop_service.settings)
        monkeypatch.setattr(watcher, "TON_MAIN_WALLET", "0:" + "11"*32)
        iid = envelope["intent_id"]
        oid = envelope["order_id"]
        address = "0:" + "11"*32
        master = canonicalize_ton_address(USDT_JETTON_MASTER_ADDRESS)
        sent = {"proof": False, "passes": 0}
        source_hash, receiver_hash = "12"*32, "34"*32
        authoritative_memo = envelope["memo"]
        atomic = int(envelope["external_amount_atomic"])

        @asynccontextmanager
        async def fake_reader(*args, **kwargs):
            yield object()

        async def fake_pass(reader, **kwargs):
            sent["passes"] += 1
            provider = kwargs["provider"]
            assert kwargs["wallet"] == address
            assert kwargs["capabilities"] == (
                ("native",) if asset == "TON" else ("jetton",)
            )
            if not sent["proof"]:
                return ProviderPass(provider, scans={
                    cap: ProviderScan((), True, "end_of_history")
                    for cap in kwargs["capabilities"]
                })
            stamp = int(time.time())
            if asset == "TON":
                obs = NativeObservation(
                    provider, source_hash, bytes.fromhex(source_hash),
                    bytes.fromhex("56"*32), payer, address, atomic,
                    stamp, 50,
                )
                expected = {
                    "observation": obs, "block_membership": True,
                    "path_finality": {source_hash: 10},
                    "native_payload_class": "text_comment_candidate",
                    "memo": authoritative_memo,
                }
            else:
                observed = (
                    receiver_hash if provider == "tonapi"
                    else source_hash
                )
                obs = TransferObservation(
                    provider, observed, bytes.fromhex(observed),
                    payer, address, master, atomic, stamp, 50,
                )
                expected = {
                    "observation": obs, "asset": "USDT",
                    "block_membership": True,
                    "transfer_direction": "incoming",
                    "path_finality": {
                        source_hash: 10, receiver_hash: 10,
                    },
                    "jetton_path": {
                        "source_transaction": observed,
                        "sender_tx": source_hash,
                        "receiver_tx": receiver_hash,
                        "notification_tx": None,
                        "internal_body_agreement": True,
                    },
                    "jetton_payload": {
                        "atomic": atomic, "sender": payer,
                        "payload_kind": "text",
                        "memo": authoritative_memo,
                    },
                    "memo": authoritative_memo,
                }
            assert kwargs["incoming_filter"](obs)
            from dataclasses import replace
            assert not kwargs["incoming_filter"](
                replace(obs, atomic=atomic+1)
            )
            assert not kwargs["incoming_filter"](
                replace(obs, source="0:"+"44"*32)
            )
            return ProviderPass(provider, scans={
                cap: ProviderScan(
                    ({"hash": source_hash},), True, "end_of_history")
                for cap in kwargs["capabilities"]
            }, observations=[
                {**expected, "memo": "wrong memo"}, expected,
            ])

        async def fake_reference(reader, result, **kwargs):
            assert len(kwargs["observations"]) == int(sent["proof"])
            if not sent["proof"]:
                return ()
            item = kwargs["observations"][0]
            assert item["memo"] == authoritative_memo
            obs = item["observation"]
            item["reference_resolution"] = "resolved"
            return (TonAPIEvent(
                source_hash if asset == "TON" else receiver_hash,
                payer, address,
                Decimal(atomic).scaleb(-9) if asset == "TON"
                else Decimal(0),
                authoritative_memo, obs.utime,
                "TON" if asset == "TON" else "JETTON",
                "" if asset == "TON" else master,
                Decimal(0) if asset == "TON" else Decimal(atomic),
            ),)

        monkeypatch.setattr(
            submission, "open_provider_reader", fake_reader
        )
        monkeypatch.setattr(submission, "run_provider_pass", fake_pass)
        monkeypatch.setattr(submission, "resolve_settlement_references",
                            fake_reference)
        async with factory() as db:
            await db.execute(text(
                "INSERT INTO efhc_core.bank_balance(key,balance) "
                "VALUES ('EFHC_MAIN',100)"
            ))
            await db.commit()
        async def assert_coin_history():
            from app.services.profile_history_service import list_profile_history_page
            from app.routes.profile_history_routes import _row_values
            async with factory() as db:
                for category in ("all", "purchases"):
                    page = await list_profile_history_page(
                        db, global_id=owner, category=category,
                    )
                    credits = [row for row in page.items
                               if row.reason == "shop_external_efhc_confirm"]
                    assert len(credits) == 1
                    record = credits[0]
                    assert record.direction == "credit"
                    assert record.asset == "EFHCm"
                    assert Decimal(record.amount_efhc) == Decimal("10")
                    # Both CSV and XLSX use the same immutable raw row.
                    exported = _row_values(record, category)
                    assert exported[9:11] == [
                        "EFHCm", "shop_external_efhc_confirm",
                    ]

        if scheduled_recovery:
            # Legacy/current issued order has no client submission
            # marker. The 600s maintenance fallback must discover it
            # through one bounded provider pass and canonical writer.
            from datetime import datetime
            from app.services import ton_inbox_service as inbox

            class RecoveryClock(datetime):
                @classmethod
                def now(cls, tz=None):
                    stamp = datetime.now(tz)
                    if int(stamp.timestamp()) % 900 == 0:
                        stamp += timedelta(seconds=1)
                    return stamp

            monkeypatch.setattr(submission, "datetime", RecoveryClock)
            sent["proof"] = True
            if scheduled_recovery == "test":
                path = Path(__file__).resolve().parents[2] / (
                    "environments/test/demo_backend/scheduler.py"
                )
                spec = importlib.util.spec_from_file_location(
                    "shop_recovery_adapter", path
                )
                adapter = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(adapter)
                monkeypatch.setattr(database_core, "db_session", factory)
                # This exact TEST adapter must never enter the broad worker.
                from unittest.mock import AsyncMock
                broad = AsyncMock(side_effect=AssertionError("not TEST scope"))
                monkeypatch.setattr(inbox, "run_tick", broad)
                assert await adapter.recover_test_shop_payments() == {
                    "status": "ok"
                }
                assert sent["passes"] == 1
                assert await adapter.recover_test_shop_payments() == {
                    "status": "skipped"
                }
                broad.assert_not_awaited()
            else:
                async with factory() as db, factory() as guard:
                    assert await inbox._try_acquire_advisory_lock(guard)
                    tick = await inbox.run_tick(
                        db, scan_new=False, shop_recovery_tick=1,
                        queued_runtime=True)
                    await db.commit()
                    assert tick.status == "ok", tick
                    assert tick.stats["shop_tail_targets"] == 1
                    assert tick.stats["shop_tail_queued"] == 1
                    assert sent["passes"] == 0
                    await guard.rollback()
                await dispatcher.dispatch_once(
                    wait_for=("shop_submission", iid),
                    kinds=("shop_submission",),
                )
                assert sent["passes"] == 1
                # A subsequent tick does not repeat a completed order.
                async with factory() as db:
                    await inbox.run_tick(
                        db, scan_new=False, shop_recovery_tick=2,
                        queued_runtime=True)
                    await db.commit()
                await dispatcher.dispatch_scheduler_tick(
                    kinds=("shop_submission",), seed=False,
                )
            async with factory() as db:
                assert sent["passes"] == 1
                assert (await db.execute(text(
                    "SELECT main_balance FROM efhc_core.users "
                    "WHERE global_id=:gid"
                ), {"gid": owner})).scalar_one() == Decimal("110")
                assert (await db.execute(text(
                    "SELECT count(*) FROM efhc_core.scheduler_task_log "
                    "WHERE global_id=:gid AND task_name IN "
                    "('shop_payment_submitted','shop_payment_check')"
                ), {"gid": owner})).scalar_one() == 0
                journal = await list_orders_for_owner(
                    db, global_id=owner, paid_only=True,
                    include_submitted=True,
                )
                assert [(str(o.id),o.status) for o in journal] == [
                    (oid,"PAID_AUTO")
                ]
            final = await client.get("/api/shopfront/intent-status",
                headers=headers, params={"intent_id": iid})
            assert final.json()["status"] == "CONFIRMED"
            await assert_coin_history()
            return

        endpoint = "/api/shopfront/intent-submitted"
        signal_headers = {**headers, "Idempotency-Key": "fixture-hint"}
        signal = {"intent_id": iid, "submitted": True}
        assert (await client.post(endpoint, headers=signal_headers,
            json={**signal,"submitted":False})).status_code == 422
        assert (await client.post(endpoint, headers=signal_headers,
            json={**signal,"tx_hash":"client-hash"})).status_code == 422
        assert (await client.post(endpoint, headers=signal_headers,
            json={**signal,"intent_id":"999999"})).status_code == 404
        first = await client.post(endpoint, headers=signal_headers,
                                  json=signal)
        assert first.status_code == 200, first.text
        assert first.json()["state"] == "pending"
        assert sent["passes"] == 1
        async with factory() as db:
            assert (await db.execute(text(
                "SELECT main_balance FROM efhc_core.users "
                "WHERE global_id=:gid"
            ), {"gid":owner})).scalar_one() == Decimal("100")
            journal = await list_orders_for_owner(
                db, global_id=owner, paid_only=True,
                include_submitted=True,
            )
            assert [(str(o.id),o.status) for o in journal] == [
                (oid,"PENDING")
            ]
        # A duplicate or malicious hint cannot start another pass
        # within the durable per-intent cooldown.
        again = await client.post(endpoint, headers=signal_headers,
                                  json=signal)
        assert again.status_code == 200 and sent["passes"] == 1
        async with factory() as db:
            await db.execute(text(
                "UPDATE efhc_core.scheduler_task_log "
                "SET created_at=NOW()-interval '6 seconds' "
                "WHERE task_name='shop_payment_check'"
            ))
            await db.execute(text(
                "UPDATE efhc_core.ton_verification_jobs SET "
                "due_at=NOW()-interval '1 second' "
                "WHERE kind='shop_submission' AND reference=:ref"
            ), {"ref": iid})
            await db.commit()
        sent["proof"] = True
        verified = await client.post(endpoint, headers=signal_headers,
                                     json=signal)
        assert verified.status_code == 200, verified.text
        assert verified.json()["state"] == "terminal"
        final = await client.get("/api/shopfront/intent-status",
            headers=headers, params={"intent_id":iid})
        assert final.json()["status"] == "CONFIRMED"
        async with factory() as db:
            assert (await db.execute(text(
                "SELECT main_balance FROM efhc_core.users "
                "WHERE global_id=:gid"
            ), {"gid":owner})).scalar_one() == Decimal("110")
            journal = await list_orders_for_owner(
                db, global_id=owner, paid_only=True,
                include_submitted=True,
            )
            assert [(str(o.id),o.status) for o in journal] == [
                (oid,"PAID_AUTO")
            ]
        assert (await client.post(endpoint, headers=signal_headers,
            json=signal)).json()["state"] == "terminal"
        assert sent["passes"] == 2
        await assert_coin_history()


@pytest.mark.asyncio
async def test_shop_recovery_batch_rotates_between_payment_windows(
    db_clean, integration_session_factory
):
    """Actual PostgreSQL: no new marker, bounded, separated windows."""
    from datetime import datetime, UTC
    from app.crud.payment_intents_crud import read_shop_recovery_batch

    factory = integration_session_factory
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=10)
    async with factory() as db:
        owner = (await db.execute(text(
            "INSERT INTO efhc_core.users(main_balance,bonus_balance) "
            "VALUES(0,0) RETURNING global_id"
        ))).scalar_one()

        async def add(when, *, status="PENDING", linked=True,
                      order_status="PENDING"):
            key = uuid.uuid4().hex
            memo = f"fixture:{key}"
            iid = (await db.execute(text(
                "INSERT INTO efhc_core.payment_intents "
                "(global_id,purpose,asset,amount_asset_d8,"
                "efhc_amount_d8,status,idempotency_key,payload,"
                "to_address,created_at,expires_at,updated_at) "
                "VALUES(:owner,'shop_external','TON',1,10,:status,"
                ":key,:memo,:receiver,:created,:expiry,:created) "
                "RETURNING id"
            ), {"owner": owner, "status": status, "key": key,
                "memo": memo, "receiver": "0:"+"11"*32,
                "created": when,
                "expiry": when + timedelta(minutes=15)})).scalar_one()
            await db.execute(text(
                "INSERT INTO efhc_core.shop_orders "
                "(global_id,type,status,quantity_efhc,expected_amount,"
                "memo,idempotency_key,extra,created_at,updated_at) "
                "VALUES(:owner,'EFHC',:status,10,1,:memo,:key,"
                "CAST(:extra AS jsonb),:created,:created)"
            ), {"owner": owner, "status": order_status,
                "memo": memo if linked else "wrong", "key": key,
                "extra": json.dumps({"intent_id": iid}),
                "created": when})
            return iid

        old = await add(now - timedelta(days=2), status="EXPIRED")
        current = await add(now - timedelta(hours=1))
        near = await add(now - timedelta(minutes=55))
        await add(now - timedelta(minutes=54), status="CANCELED")
        await add(now - timedelta(minutes=53), linked=False)
        await add(now - timedelta(minutes=52), order_status="PAID_AUTO")
        await add(now - timedelta(days=11), status="EXPIRED")
        await db.commit()

        async def batch(tick, limit=32):
            return [
                row["id"] for row in (
                    await read_shop_recovery_batch(db, {
                        "cutoff": cutoff, "tick_no": tick,
                        "limit": limit,
                    })
                ).mappings().all()
            ]

        assert await batch(1) == [old]
        assert await batch(2) == [current, near]
        assert await batch(3) == [near]
        assert await batch(4) == [old]
        assert await batch(2, 1) == [current]


@pytest.mark.asyncio
@pytest.mark.parametrize("sdk_key", ["provided", "omitted", "null"])
async def test_scoped_wallet_proof_adds_only_verified_additional_binding(
    db_clean, integration_session_factory, monkeypatch, sdk_key
):
    import base64
    from app.lib.time import utcnow
    from app.services import tonconnect_proof_service as proof_service
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
    )

    factory = integration_session_factory
    monkeypatch.setattr(database_core, "new_session", factory)
    monkeypatch.setattr(shopfront_session, "new_session", factory)
    monkeypatch.setattr(shopfront_session, "get_session_factory",
                        lambda: factory)
    monkeypatch.setattr(hub_shop_http_boundary, "new_session", factory)
    monkeypatch.setattr(shopfront_routes, "new_session", factory)
    monkeypatch.setattr(security_core, "_get_secret_key",
                        lambda: "synthetic-scope-signing-secret-only")
    monkeypatch.setattr(proof_service, "_get_secret_key",
                        lambda: "synthetic-proof-secret-only")
    origin = "https://shop-fixture.invalid"
    monkeypatch.setenv("HUB_EFHC_BUY_URL", "")
    # Native TON proof uses the configured root domain; Shop retains its path.
    monkeypatch.setenv("APP_URL", origin)
    monkeypatch.setenv("FRONTEND_URL", origin + "/efhc/")
    primary = "0:" + "11" * 32
    additional = "0:" + "22" * 32
    foreign = "0:" + "33" * 32
    async with factory() as db:
        owners = []
        identities = []
        for i, provider in enumerate(("telegram", "telegram", "google")):
            gid = (await db.execute(text(
                "INSERT INTO efhc_core.users DEFAULT VALUES "
                "RETURNING global_id"
            ))).scalar_one()
            identity = UserIdentity(
                global_id=gid, provider=provider,
                provider_subject=(str(900000000 + i) if i < 2
                                  else "google-fixture-subject"),
                status="active", is_primary=True, is_verified=True,
                verified_at=utcnow(),
            )
            db.add(identity)
            await db.flush()
            owners.append(gid)
            identities.append(identity.id)
        for gid, address in ((owners[0], primary), (owners[1], foreign)):
            await db.execute(text(
                "INSERT INTO efhc_core.wallet_bindings "
                "(global_id,wallet_address,is_primary,is_active,"
                "proof_verified,proof_verified_at) "
                "VALUES(:gid,:addr,TRUE,TRUE,TRUE,NOW())"
            ), {"gid": gid, "addr": address})
        await db.commit()

    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )

    async def synthetic_key(**_kwargs):
        return public_key, "test_resolved_key"

    monkeypatch.setattr(proof_service, "_resolve_public_key", synthetic_key)
    sessions = AuthSessionService(factory)
    app = FastAPI()
    app.include_router(shopfront_routes.router, prefix="/api")
    from app.deps import get_db
    from app.identity.auth_dependencies import get_auth_session_service
    from app.routes import wallets_routes

    async def scoped_db():
        async with factory() as db:
            yield db

    app.include_router(wallets_routes.router, prefix="/api")
    app.dependency_overrides[get_db] = scoped_db
    app.dependency_overrides[get_auth_session_service] = lambda: sessions
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://isolated"
    ) as client:
        async def scope(index):
            gid = global_id_from_database(owners[index])
            native = await sessions.issue(
                global_id=gid, identity_id=identities[index],
                ttl=timedelta(minutes=30),
            )
            auth = await sessions.authenticate(native.token)
            handoff = await hub_routes.create_efhc_handoff(
                FinancialReadOwner(global_id=owners[index],
                                   provider_tg_id=None), auth,
            )
            grant = parse_qs(urlparse(handoff.redirect_url).fragment)["token"][0]
            headers = {"X-EFHC-Handoff": grant, "Origin": origin}
            assert (await client.post(
                "/api/shopfront/wallet-proof", headers=headers
            )).status_code == 401
            exchanged = await client.post(
                "/api/shopfront/session/exchange", headers=headers
            )
            assert exchanged.status_code == 200, exchanged.text
            return {**headers, "X-EFHC-Handoff": exchanged.json()["token"]}

        headers = await scope(0)
        same_owner_other_scope = await scope(0)
        other_owner = await scope(1)
        social_scope = await scope(2)
        proof_path = "/api/shopfront/wallet-proof"
        bind_path = "/api/shopfront/wallet-bind"
        assert (await client.post(proof_path, headers={
            **headers, "Origin": "https://wrong-origin.invalid"
        })).status_code == 401
        async def signed_payload(address, selected_scope=None):
            challenge = await client.post(
                proof_path, headers=headers if selected_scope is None else selected_scope
            )
            assert challenge.status_code == 200, challenge.text
            issued = challenge.json()
            assert issued["domain"] == "shop-fixture.invalid"
            timestamp = int(utcnow().timestamp())
            message = proof_service.build_ton_proof_message(
                address=proof_service.parse_ton_address(address),
                domain=issued["domain"], timestamp=timestamp,
                payload=issued["ton_proof_payload"],
            )
            return {
                "address": address, "wallet_app": "mytonwallet",
                "payload_token": issued["payload_token"],
                "public_key": public_key.hex(), "network": "-239",
                "proof": {
                    "timestamp": timestamp,
                    "domain": {"lengthBytes": len(issued["domain"]),
                               "value": issued["domain"]},
                    "signature": base64.b64encode(
                        private_key.sign(message)
                    ).decode("ascii"),
                    "payload": issued["ton_proof_payload"],
                    "state_init": "synthetic-not-a-chain-query",
                },
            }

        social_address = "0:" + "44" * 32
        social_payload = await signed_payload(social_address, social_scope)
        social_bound = await client.post(
            bind_path,
            headers={**social_scope, "Idempotency-Key": uuid.uuid4().hex},
            json=social_payload,
        )
        assert social_bound.status_code == 200, social_bound.text
        assert social_bound.json()["wallet_address"] == social_address
        social_conflict = await client.post(
            bind_path,
            headers={**social_scope, "Idempotency-Key": uuid.uuid4().hex},
            json=await signed_payload(foreign, social_scope),
        )
        assert social_conflict.status_code == 409, social_conflict.text
        async with factory() as db:
            result = (await db.execute(text(
                "SELECT tg_id,is_primary,is_active,proof_verified "
                "FROM efhc_core.wallet_bindings "
                "WHERE global_id=:gid AND wallet_address=:addr"
            ), {"gid": owners[2], "addr": social_address})).one()
            assert tuple(result) == (None, True, True, True)

        social_native = await sessions.issue(
            global_id=global_id_from_database(owners[2]),
            identity_id=identities[2], ttl=timedelta(minutes=30),
        )
        native_headers = {"Authorization": "Bearer " + social_native.token}
        native_issued = await client.get(
            "/api/wallets/tonconnect/proof-payload", headers=native_headers
        )
        assert native_issued.status_code == 200, native_issued.text
        issued = native_issued.json()
        native_address = "0:" + "66" * 32
        timestamp = int(utcnow().timestamp())
        native_message = proof_service.build_ton_proof_message(
            address=proof_service.parse_ton_address(native_address),
            domain=issued["domain"], timestamp=timestamp,
            payload=issued["ton_proof_payload"],
        )
        native_payload = {
            "address": native_address, "wallet_app": "mytonwallet",
            "payload_token": issued["payload_token"], "network": "-239",
            "public_key": public_key.hex(),
            "proof": {
                "timestamp": timestamp,
                "domain": {"lengthBytes": len(issued["domain"]),
                           "value": issued["domain"]},
                "signature": base64.b64encode(
                    private_key.sign(native_message)
                ).decode("ascii"),
                "payload": issued["ton_proof_payload"],
                "state_init": "synthetic-not-a-chain-query",
            },
        }
        denied = await client.post(
            bind_path, headers={**social_scope, "Idempotency-Key": uuid.uuid4().hex},
            json=native_payload,
        )
        assert denied.status_code == 400, denied.text
        native_bound = await client.post(
            "/api/wallets/connect",
            headers={**native_headers, "Idempotency-Key": uuid.uuid4().hex},
            json=native_payload,
        )
        assert native_bound.status_code == 200, native_bound.text
        async with factory() as db:
            result = (await db.execute(text(
                "SELECT tg_id,is_primary,is_active,proof_verified "
                "FROM efhc_core.wallet_bindings "
                "WHERE global_id=:gid AND wallet_address=:addr"
            ), {"gid": owners[2], "addr": native_address})).one()
            assert tuple(result) == (None, False, True, True)

        payload = await signed_payload(additional)
        if sdk_key == "omitted":
            payload.pop("public_key")
        elif sdk_key == "null":
            payload["public_key"] = None
        key = uuid.uuid4().hex
        mismatched = await client.post(bind_path, headers={
            **headers, "Idempotency-Key": key},
            json={**payload, "public_key": "ff" * 32},
        )
        assert mismatched.status_code == 400, mismatched.text
        assert mismatched.json()["detail"] == "SHOP_WALLET_PROOF_INVALID"
        for wrong in (same_owner_other_scope, other_owner):
            assert (await client.post(
                bind_path, headers={**wrong, "Idempotency-Key": key},
                json=payload,
            )).status_code == 400
        assert (await client.post(
            bind_path, headers={**headers, "Idempotency-Key": key,
                                "Origin": "https://wrong-origin.invalid"},
            json=payload,
        )).status_code == 401
        bad = {**payload, "proof": {**payload["proof"],
                                  "signature": base64.b64encode(
                                      b"0" * 64).decode()}}
        assert (await client.post(bind_path, headers={
            **headers, "Idempotency-Key": key}, json=bad)
        ).status_code == 400
        bound = await client.post(bind_path, headers={
            **headers, "Idempotency-Key": key}, json=payload)
        assert bound.status_code == 200, bound.text
        assert bound.json()["wallet_address"] == additional
        again = await client.post(bind_path, headers={
            **headers, "Idempotency-Key": key}, json=payload)
        assert again.status_code == 200, again.text
        assert again.json() == bound.json()
        wrong_address = await client.post(bind_path, headers={
            **headers, "Idempotency-Key": key},
            json=await signed_payload("0:" + "55" * 32))
        assert wrong_address.status_code == 409, wrong_address.text
        replay = await client.post(bind_path, headers={
            **headers, "Idempotency-Key": uuid.uuid4().hex}, json=payload)
        assert replay.status_code == 409, replay.text

        conflict = await client.post(bind_path, headers={
            **headers, "Idempotency-Key": uuid.uuid4().hex},
            json=await signed_payload(foreign))
        assert conflict.status_code == 409, conflict.text
        async with factory() as db:
            rows = (await db.execute(text(
                "SELECT global_id,wallet_address,is_primary,is_active,"
                "proof_verified FROM efhc_core.wallet_bindings "
                "WHERE global_id IN (:first,:second) "
                "ORDER BY global_id,wallet_address"
            ), {"first": owners[0], "second": owners[1]})).all()
            assert [tuple(row) for row in rows] == [
                (owners[0], primary, True, True, True),
                (owners[0], additional, False, True, True),
                (owners[1], foreign, True, True, True),
            ]


@pytest.mark.asyncio
async def test_shop_abort_observed_memo_semantics(
    db_clean, integration_session_factory,
):
    """A wrapped chain receipt fences cancellation of its own intent."""
    from app.services.hub_shop_write_service import (
        recover_unpaid_shop_intent,
    )

    async with integration_session_factory() as db:
        gid = int((await db.execute(text(
            "INSERT INTO efhc_core.users DEFAULT VALUES "
            "RETURNING global_id"
        ))).scalar_one())
        owner = str(global_id_from_database(gid))
        for n in range(3):
            key = f"synthetic-abort-{n}"
            iid = int((await db.execute(text("""
                INSERT INTO efhc_core.payment_intents
                    (global_id,purpose,asset,amount_asset_d8,
                     efhc_amount_d8,status,idempotency_key,payload,
                     to_address,created_at,expires_at,updated_at)
                VALUES (:gid,'shop_external','USDT',3,10,'PENDING',
                    :key,:placeholder,:to,NOW(),
                    NOW()+interval '15 min',NOW())
                RETURNING id
            """), {"gid": gid, "key": key, "placeholder": key,
                   "to": "0:"+"11"*32}
            )).scalar_one())
            memo = f"EFHC2:shop_external:{iid}:G{owner}:USDT:3000000"
            await db.execute(text(
                "UPDATE efhc_core.payment_intents SET payload=:memo "
                "WHERE id=:iid"
            ), {"memo": memo, "iid": iid})
            oid = int((await db.execute(text("""
                INSERT INTO efhc_core.shop_orders
                    (global_id,type,status,memo,idempotency_key,extra)
                VALUES (:gid,'NFT','PENDING',:memo,:key,
                    jsonb_build_object('intent_id',CAST(:iid AS text)))
                RETURNING id
            """), {"gid": gid,"key": key,"iid": str(iid),"memo": memo}
            )).scalar_one())
            variants = [
                "JETTON_TRANSFER|FORWARD_PAYLOAD=" + memo + "1",
                "unknown receipt",
            ]
            if n < 2:
                wrapper = (
                    "JETTON_TRANSFER|FORWARD_PAYLOAD=" if n == 0 else
                    "JETTON_TRANSFER_NOTIFICATION|FORWARD_PAYLOAD="
                )
                variants.append(wrapper + memo)
            for idx, received in enumerate(variants):
                tx = hashlib.sha256(
                    f"cancel-memo-{n}-{idx}".encode()
                ).hexdigest()
                await db.execute(text("""
                    INSERT INTO efhc_core.ton_inbox_logs
                        (tx_hash,from_address,to_address,amount,memo,
                         status,created_at,updated_at)
                    VALUES (:tx,:sender,:recipient,0,:memo,
                        'pending_manual',NOW(),NOW())
                """), {"tx": tx, "sender": "0:"+"22"*32,
                       "recipient": "0:"+"11"*32, "memo": received})
            result = await recover_unpaid_shop_intent(
                db, global_id=owner, intent_id=iid,
                wallet_outcome="user_rejected",
            )
            assert result is (n == 2)
            statuses = (await db.execute(text(
                "SELECT p.status,o.status FROM "
                "efhc_core.payment_intents p,efhc_core.shop_orders o "
                "WHERE p.id=:iid AND o.id=:oid"
            ), {"iid": iid,"oid": oid})).one()
            assert tuple(statuses) == (
                ("PENDING","PENDING") if n < 2 else
                ("CANCELED","CANCELED")
            )
        await db.rollback()
