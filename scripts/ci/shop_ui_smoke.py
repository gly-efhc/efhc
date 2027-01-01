import functools,http.server,json,pathlib,threading,os,tempfile,re,base64
from playwright.sync_api import sync_playwright, expect, TimeoutError as PlaywrightTimeoutError
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
root=pathlib.Path(tempfile.mkdtemp(prefix='shop-ui-'))
out=pathlib.Path(os.environ['SHOP_EXPORT_DIRECTORY']).resolve()
report_dir=pathlib.Path(os.environ['SHOP_REPORT_DIRECTORY']);report_dir.mkdir(parents=True,exist_ok=True)
link=root/'efhc'
if not link.exists():link.symlink_to(out,target_is_directory=True)
# The official desktop chooser eagerly creates an HTTP QR request before
# selecting an injected wallet. A JS-only registry makes its universal
# bridge list empty and starts an impossible upstream retry loop. Serve a
# real, inert local SSE stream; it never emits wallet events or signs.
qr_bridge_shutdown=threading.Event()
class FixtureHttpHandler(http.server.SimpleHTTPRequestHandler):
 def do_GET(self):
  if urlsplit(self.path).path!='/fixture-bridge/events':
   return super().do_GET()
  self.close_connection=True
  self.send_response(200)
  self.send_header('Content-Type','text/event-stream')
  self.send_header('Cache-Control','no-cache')
  self.send_header('Connection','close')
  self.end_headers()
  try:
   for _ in range(240):
    self.wfile.write(b': synthetic read-only bridge heartbeat\\n\\n')
    self.wfile.flush()
    if qr_bridge_shutdown.wait(0.25):break
  except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
   # The SDK closes this standby stream when an injected wallet is chosen.
   pass
 def log_request(self,code='-',size='-'):
  if urlsplit(self.path).path=='/fixture-bridge/events':
   self.log_message('Synthetic QR bridge GET %s',code)
  else:super().log_request(code,size)

httpd=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(FixtureHttpHandler,directory=str(root)))
threading.Thread(target=httpd.serve_forever,daemon=True).start()
origin=f'http://127.0.0.1:{httpd.server_port}'
# Use the real browser display-cache storage identifier, not a separate test contract.
cache_source=(pathlib.Path(__file__).resolve().parents[2]/'frontend/src/lib/userDataCache.ts').read_text()
cache_key_match=re.search(r'^const KEY = "([^"]+)";',cache_source,re.MULTILINE)
assert cache_key_match is not None
native_cache_key=cache_key_match.group(1)
common=dict(description='Synthetic local fixture',ton_enabled=True,usdt_enabled=True,methods={'TON':{'price':'2.00'},'USDT':{'price':'3.00'}},image_url=None,status='live',action_mode='checkout',delivery_mode='manual',quantity_efhc=None)
items=[dict(common,sku='EFHC_VIP_NFT_ANY',title='EFHC VIP NFT',item_type='NFT_VIP',sort_order=2000),dict(common,sku='EFHC_VIP_NFT_SELECTED_PRICE',title='Selected VIP price',item_type='NFT_VIP_SELECTED_PRICE',sort_order=2010),dict(common,sku='EFHC_VIP_NFT_NUMBER_7351',title='EFHC VIP NFT #7351',item_type='NFT_VIP_NUMBER',sort_order=2100)]
bootstrap=dict(mode='handoff_bound',tg_linked=True,global_id='8000007351',wallet_linked=False,active_wallet_address=None,wallets=[],wallet_sync_required=False,bot_open_url=None,telegram_sync_url=None,wallet_sync_url=None,storefront_mode='browser_shop_mvp',access_mode='telegram_handoff',future_game_entry_enabled=False,available_modules=['catalog','checkout'],flow_truth=None,active_payment=None,intent_history=[])
profile=dict(global_id='8000007351',username='Shop fixture',main_balance='100.00000000',bonus_balance='10.00000000',wallets=[],orders=[],access_mode='telegram_handoff',profile_mode='web_profile',bot_open_url=None,wallet_sync_url=None,telegram_sync_url=None,intent_history=[])
def run_case(browser, label, width, height, mobile=False):
 requests=[];errors=[];registry_requests=[];error_evidence=[];network_failures=[];qr_bridge_requests=[]
 phase='initial'
 handoff='synthetic-local-session'
 scope='synthetic-verified-shop-scope-'+label
 exchanged=False
 delayed_guest=None
 picker_case=label.startswith('wallet-picker-')
 reload_review_case=label=='mobile-review-reload'
 native_owner_change=(mobile and not picker_case and not reload_review_case or
                      label=='desktop-payment-rejected')
 # This additional rendered case is entirely synthetic. The browser's actual
 # official TonConnect SDK talks to an injected wallet API, not a mocked page.
 payment_case=label.startswith('desktop-payment-rejected')
 retry_case=label.endswith('-retry')
 restored_case=label=='desktop-payment-rejected-restored'
 retained_case=label=='desktop-payment-rejected-retained-selection'
 source='0:'+('1'*64); recipient='0:'+('2'*64); beneficiary_wallet='0:'+('4'*64)
 def raw_address(address):
  if ':' in address:
   return address
  decoded=base64.urlsafe_b64decode(address+'='*(-len(address)%4))
  return f'{int.from_bytes(decoded[1:2],"big",signed=True)}:{decoded[2:34].hex()}'
 wallet_app='efhc-ci-wallet'; wallet_name='EFHC CI Wallet'; wallet_id='7351'
 intent_id='7352'; order_id='7353'
 now=datetime.now(timezone.utc); expires=(now+timedelta(minutes=15)).isoformat()
 linked_wallet=dict(id=wallet_id,wallet_address=beneficiary_wallet,wallet_app=wallet_app,is_primary=True,is_active=True,proof_verified=True,created_at=now.isoformat())
 fixture_wallets=[linked_wallet]
 if picker_case and label.endswith('-multi'):
  fixture_wallets.append(dict(
   linked_wallet, id='7354', wallet_address='0:'+('3'*64),
   is_primary=False,
  ))
 case_bootstrap=(
  dict(bootstrap, wallet_linked=True, active_wallet_address=beneficiary_wallet,
       wallets=fixture_wallets)
  if payment_case or picker_case or reload_review_case else bootstrap
 )
 case_profile=(
  dict(profile, wallets=fixture_wallets)
  if payment_case or picker_case or reload_review_case else profile
 )
 # A verified Shop identity may have no linked wallet; accurately reflect
 # the signed bootstrap readiness contract rather than a null placeholder.
 case_bootstrap=dict(case_bootstrap,flow_truth=dict(
  handoff_configured=True,handoff_mode='connected',
  wallet_linked=case_bootstrap['wallet_linked'],
  wallet_sync_required=False,wallet_ready=case_bootstrap['wallet_linked'],
  wallet_blocked=False,action_allowed=True,action_denied=False,
  readiness_state='ready',primary_cta='open_browser_shop',
  active_intent=None,active_order_id=None,active_order_status=None,
  product_state='created',next_action='open_browser_shop',
  return_path='web_profile',canonical_center='web_profile',
  next_step='create_intent',blocker_codes=[],browser_shop_path='/shop/',
  truth_label='shop_hub_truth_layer'))

 issued=aborted=False
 abort_attempts=0
 native_owner="8000007353"
 guest_token="synthetic-native-guest-token-"+("a"*32)
 report={'viewport':f'{width}x{height}','route':'/efhc/shop/','synthetic':True}
 context=browser.new_context(viewport={'width':width,'height':height},is_mobile=mobile,has_touch=mobile,service_workers='block')
 try:
  if payment_case or reload_review_case:
   # The public SDK registry and native JS bridge are the only wallet doubles.
   # Even on unexpected methods this transport cannot sign or broadcast.
   context.add_init_script("""
    (() => {
      const source = %s; const keepRestored = %s;
      const deviceInfo = {platform:'chrome',appName:'efhc-ci-wallet',appVersion:'1.0.0',maxProtocolVersion:2,features:['SendTransaction',{name:'SendTransaction',maxMessages:4}]};
      const walletInfo = {name:'EFHC CI Wallet',app_name:'efhc-ci-wallet',image:'https://shop-fixture.invalid/wallet.png',about_url:'https://shop-fixture.invalid/',platforms:['chrome']};
      const connectEvent = (challenge) => ({event:'connect',id:1,payload:{device:deviceInfo,items:[{name:'ton_addr',address:source,network:'-239',publicKey:'1'.repeat(64),walletStateInit:'synthetic-state-init'},...(challenge ? [{name:'ton_proof',proof:{timestamp:Math.trunc(Date.now()/1000),domain:{lengthBytes:9,value:'127.0.0.1'},signature:btoa(String.fromCharCode(0).repeat(64)),payload:challenge.payload}}] : [])]}});

      window.__shopWalletSimulation={connections:0,restorations:0,disconnects:0,requests:[],rejected:0};
      window.efhcCiWallet={tonconnect:{
        deviceInfo,walletInfo,protocolVersion:2,isWalletBrowser:false,
        connect:async (_version,request) => {
          window.__shopWalletSimulation.connections++;
          if (!request.items.some(x=>x.name==='ton_addr')) throw new Error('Missing address request');
          if (keepRestored) localStorage.setItem('fixture.wallet.connected','true');
          return connectEvent(request.items.find(x=>x.name==='ton_proof'));
        },
        restoreConnection:async () => {
          if (keepRestored && localStorage.getItem('fixture.wallet.connected')==='true') {
            window.__shopWalletSimulation.restorations++;
            return connectEvent();
          }
          return {event:'connect_error',id:0,payload:{code:100,message:'No restored session'}};
        },
        listen:() => () => {},
        send:async (request) => {
          window.__shopWalletSimulation.requests.push(request);
          localStorage.setItem('fixture.wallet.rpc_count',String(Number(localStorage.getItem('fixture.wallet.rpc_count') || 0)+1));
          if (request.method==='sendTransaction') window.__shopWalletSimulation.rejected++;
          return {id:request.id,error:{code:300,message:'Synthetic refusal; transaction was never signed'}};
        },
        disconnect:() => {
          window.__shopWalletSimulation.disconnects++;
          localStorage.setItem('fixture.wallet.disconnect_count',String(Number(localStorage.getItem('fixture.wallet.disconnect_count') || 0)+1));
          if (keepRestored) localStorage.removeItem('fixture.wallet.connected');
        }
      }};
    })();
   """ % (json.dumps(source),json.dumps(restored_case or retained_case)))
  if native_owner_change:
   # This is a previous browser-native display owner, NOT the signed Shop owner.
   # The real native guest reauthentication must not remount scoped Shop checkout.
   context.add_init_script("""
    try {
      sessionStorage.setItem(%s, JSON.stringify({owner:'8000007352',entries:[]}));
      window.__shopNativeOwnerChanges=0;
      window.addEventListener('efhc:user-owner-changed',()=>window.__shopNativeOwnerChanges++);
    } catch {}
   """ % json.dumps(native_cache_key))
  native_cors={
   'Access-Control-Allow-Origin':origin,'Access-Control-Allow-Credentials':'true',
   'Access-Control-Allow-Methods':'GET, POST, OPTIONS',
   'Access-Control-Allow-Headers':'Authorization, Content-Type, X-EFHC-Test-CSRF',
  }
  def route(r):
   nonlocal exchanged,delayed_guest,issued,aborted,abort_attempts
   u=r.request.url;method=r.request.method
   path=urlsplit(u).path
   if native_owner_change and path in ('/api/auth/session','/api/staging/guest'):
    if method=='OPTIONS':
     return r.fulfill(status=204,headers=native_cors)
    if path.endswith('/staging/guest') and method=='POST':
     # Hold real guest authentication until the signed checkout is actually visible.
     assert delayed_guest is None
     delayed_guest=r
     return
    if method=='GET' and path.endswith('/auth/session'):
     if r.request.headers.get('authorization')!='Bearer '+guest_token:
      return r.fulfill(status=401,content_type='application/json',body=json.dumps({'detail':'AUTH_SESSION_REQUIRED'}),headers=native_cors)
     return r.fulfill(status=200,content_type='application/json',body=json.dumps({
      'global_id':native_owner,'provider':'guest','roles':[],
     }),headers=native_cors)
    return r.abort()
   if (payment_case or reload_review_case) and path.rsplit('/',1)[-1].startswith('wallets-') and path.endswith('.json'):
    # Observe only host/path, never tokens. Recognize the official current
    # registry and its upstream GitHub-hosted distribution.
    host=urlsplit(u).hostname
    accepted=(host=='config.ton.org' and path.startswith('/wallets-')) or (host=='raw.githubusercontent.com' and path.startswith('/ton-connect/wallets-list/'))
    registry_requests.append({'host':host,'path':path,'intercepted':accepted})
    if not accepted: return r.abort()
    injected={'name':wallet_name,'app_name':wallet_app,'image':'https://shop-fixture.invalid/wallet.png','about_url':'https://shop-fixture.invalid/','platforms':['chrome'],'rank':1,'features':[{'name':'SendTransaction','maxMessages':4}],'bridge':[{'type':'js','key':'efhcCiWallet'}]}
    # The second registry entry is a display-only local QR standby; no wallet
    # bridge messages or transaction writes are permitted. The user action
    # below still chooses the actual injected JS bridge by its exact name.
    standby={'name':'Synthetic QR standby','app_name':'synthetic-qr-standby','image':origin+'/efhc/assets/efhc/efhc_coin_64.png','about_url':origin+'/fixture-wallet','universal_url':origin+'/fixture-wallet','platforms':['chrome','ios','android'],'rank':999,'features':[{'name':'SendTransaction','maxMessages':4}],'bridge':[{'type':'sse','url':origin+'/fixture-bridge'}]}
    return r.fulfill(status=200,content_type='application/json',headers={'Access-Control-Allow-Origin':'*'},body=json.dumps([injected,standby]))
   if path.startswith('/fixture-bridge/') or path=='/fixture-wallet':
    qr_bridge_requests.append({'phase':phase,'method':method,'path':path})
    if u.startswith(origin+'/') and method=='GET' and path=='/fixture-bridge/events':
     return r.continue_()
    return r.abort()
   if '/shopfront/' in u:
    path=urlsplit(u).path
    supplied=r.request.headers.get('x-efhc-handoff')
    native_bearer=r.request.headers.get('authorization')
    csrf=r.request.headers.get('x-efhc-test-csrf')
    cors={'Access-Control-Allow-Origin':origin,'Access-Control-Allow-Credentials':'true','Access-Control-Allow-Methods':'GET, POST, OPTIONS','Access-Control-Allow-Headers':'X-EFHC-Handoff, Content-Type, Idempotency-Key, X-Idempotency-Key'}
    if method=='OPTIONS':
     return r.fulfill(status=204,headers=cors)
    requests.append({'url':u.split('?')[0],'method':method,'scoped':supplied==scope,'native_bearer':bool(native_bearer),'csrf':bool(csrf)})
    if method=='POST' and path.endswith('/shopfront/session/exchange'):
     if exchanged or supplied!=handoff or native_bearer or csrf:
      return r.fulfill(status=401,content_type='application/json',body=json.dumps({'detail':'SHOP_SESSION_INVALID'}),headers=cors)
     exchanged=True
     body={'token':scope,'global_id':profile['global_id'],'expires_at':(datetime.now(timezone.utc)+timedelta(minutes=15)).isoformat()}
    elif (payment_case or reload_review_case) and method=='POST' and path.endswith('/shopfront/wallet-proof'):
     assert exchanged and supplied==scope and not native_bearer and not csrf
     body={'ton_proof_payload':'synthetic-shop-proof','payload_token':'synthetic-shop-proof-token-slug','domain':'127.0.0.1','expires_at':expires}
    elif payment_case and method=='POST' and path.endswith('/shopfront/wallet-bind'):
     assert exchanged and supplied==scope and not native_bearer and not csrf
     submitted=r.request.post_data_json
     assert raw_address(submitted['address'])==source and submitted['proof']['payload']=='synthetic-shop-proof',submitted
     assert submitted['payload_token']=='synthetic-shop-proof-token-slug'
     assert submitted['proof']['domain']=={'lengthBytes':9,'value':'127.0.0.1'}
     # Structurally valid, intentionally non-cryptographic fixture proof. The
     # real backend cryptographic verifier is covered in the isolated PG lane.
     assert base64.b64decode(submitted['proof']['signature'],validate=True)==bytes(64)
     assert not issued and not aborted
     fixture_wallets.append(dict(linked_wallet,id='9352',wallet_address=source,is_primary=False))
     body={'wallet_id':'9352','wallet_address':source,'is_connected':True}
    elif payment_case and method=='POST' and path.endswith(('/shopfront/create-intent','/shopfront/intent-abort')):
     assert exchanged and supplied==scope and not native_bearer and not csrf
     request=r.request.post_data_json
     if path.endswith('/create-intent'):
      assert not issued and not aborted, 'Duplicate synthetic intent'
      assert request['sku']=='EFHC_VIP_NFT_ANY' and request['quantity']==1 and request['pay_method']=='TON',request
      assert raw_address(request['payer_wallet'])==source and raw_address(request['payer_wallet'])!=beneficiary_wallet,request
      assert raw_address(request['delivery_wallet'])==beneficiary_wallet,request
      issued=True
      body=dict(global_id=profile['global_id'],intent_id=intent_id,order_id=order_id,item_type='NFT_VIP',pay_method='TON',payer_wallet=source,delivery_wallet=beneficiary_wallet,amount='2.00',external_amount_atomic='2000000000',external_decimals=9,external_amount_display='2.00',memo='synthetic-ci',to_wallet=recipient,expires_at=expires,tonconnect_tx=dict(validUntil=int((now+timedelta(minutes=10)).timestamp()),network='-239',messages=[dict(address=recipient,amount='2000000000')]))
     else:
      assert issued and not aborted and request=={'intent_id':intent_id,'wallet_outcome':'user_rejected'},request
      abort_attempts+=1
      if retry_case and abort_attempts==1:
       return r.fulfill(status=401,content_type='application/json',body=json.dumps({'detail':'DEMO_SESSION_REQUIRED'}),headers=cors)
      aborted=True
      body=dict(ok=True,intent_id=intent_id,status='CANCELED')
    elif method=='GET':
     if not exchanged or supplied!=scope or native_bearer or csrf:
      return r.fulfill(status=401,content_type='application/json',body=json.dumps({'detail':'SHOP_SESSION_INVALID'}),headers=cors)
     if path.endswith('/shopfront/catalog'):body={'items':items+([dict(common,sku='EFHC_PACKAGE_10',title='EFHC 10',item_type='EFHC_PACKAGE',quantity_efhc='10.00000000',sort_order=10)] if picker_case or not case_bootstrap['wallet_linked'] else [])}
     elif path.endswith('/shopfront/profile'):body=case_profile
     elif path.endswith('/shopfront/bootstrap'):
      body=dict(case_bootstrap)
      if issued and not aborted:
       body['active_payment']=dict(id=intent_id,purpose='SHOP',asset='TON',amount_asset_d8='200000000',status='PENDING',payload='synthetic-ci',to_address=recipient,created_at=now.isoformat(),expires_at=expires)
     elif payment_case and path.endswith('/shopfront/intent-status') and issued:
      body=dict(id=intent_id,purpose='SHOP',asset='TON',amount_asset_d8='200000000',status='CANCELED' if aborted else 'PENDING',payload='synthetic-ci',to_address=recipient,created_at=now.isoformat(),expires_at=expires)
     else:return r.abort()
    else:return r.abort()
    return r.fulfill(status=200,content_type='application/json',body=json.dumps(body),headers=cors)
   if u.startswith(origin+'/'):return r.continue_()
   return r.abort()
  context.route('**/*',route)
  page=context.new_page()
  def capture_pageerror(error):
   errors.append(str(error))
   error_evidence.append({
    'phase':phase,'message':str(error),
    'stack':getattr(error,'stack',None),
   })
  def capture_request_failure(request):
   parsed=urlsplit(request.url)
   network_failures.append({
    'phase':phase,'host':parsed.hostname,'path':parsed.path,
    'method':request.method,'error':request.failure,
   })
  page.on('pageerror',capture_pageerror)
  page.on('requestfailed',capture_request_failure)
  query='?shopLocale=ru&method=TON' if picker_case else ''
  response=page.goto(
   origin+'/efhc/shop/'+query+'#token='+handoff,
   wait_until='domcontentloaded',
  )
  assert response.status==200
  report['final_url']=page.url
  anyvip=page.locator('[data-shop-vip-buy="any"]');anyvip.wait_for(state='visible',timeout=25000)
  selected=page.locator('[data-shop-vip-buy="selected"]')
  # The static catalogue shell is visible before the scoped exchange and
  # owner/catalog reads complete. Wait for the actual enabled controls.
  expect(anyvip).to_be_enabled(timeout=25000)
  expect(selected).to_be_visible(timeout=25000)
  expect(selected).to_be_enabled(timeout=25000)
  assert selected.is_visible() and anyvip.is_enabled() and selected.is_enabled()
  controls=page.locator('.efhc-shop-catalog-tabs > *, .efhc-shop-catalog-tabs .efhc-shop-currency-select')
  currency=page.locator('.efhc-shop-currency-select')
  expect(currency).to_be_visible()
  assert currency.evaluate("(el) => el.getBoundingClientRect().width > 0")
  currency.click()
  currency_dialog=page.locator('[role="dialog"][aria-labelledby="shopCurrencyTitle"]')
  expect(currency_dialog).to_be_visible()
  assert currency_dialog.locator('[data-shop-currency-choice] > span:first-child').all_text_contents()==['GRAM','USDT','EFHC']
  expect(currency_dialog.locator('[data-shop-currency-choice][aria-pressed="true"]')).to_have_count(1)
  page.keyboard.press('Escape')
  expect(currency_dialog).to_have_count(0)
  expect(currency).to_be_focused()
  report['render']='PASS';report['vip_elements']='PASS'
  expect(page.locator('[data-shop-payment-wallet-choice]')).to_have_count(0)
  if payment_case or picker_case or reload_review_case:
   linked=page.locator('[data-shop-account-linked-wallets]')
   expect(linked).to_be_visible(timeout=15000)
   copy=linked.locator('[data-wallet-address-copy-control]').first
   expect(copy).to_be_visible()
   code=linked.locator('code').first
   full=code.get_attribute('title')
   assert raw_address(full)==beneficiary_wallet
   assert code.inner_text()==full[:6]+'…'+full[-6:]
   # Intercept only the native clipboard sink, never wallet/payment RPCs.
   page.evaluate("""() => {
    Object.defineProperty(navigator, 'clipboard', {configurable:true,
      value:{writeText:async value => { window.__efhcCopiedWallet = value; }}})
   }""")
   copy.click()
   assert raw_address(page.evaluate("() => window.__efhcCopiedWallet"))==beneficiary_wallet
   assert not issued and not aborted

  if not case_bootstrap['wallet_linked']:
   unlinked_package=page.locator('[data-browser-shop-package-slot="10"]')
   expect(unlinked_package).to_be_enabled(timeout=15000)
   unlinked_package.click()
   unlinked_checkout=page.locator('[role="dialog"][aria-labelledby="checkoutTitle"]')
   expect(unlinked_checkout).to_be_visible()
   expect(unlinked_checkout.locator('[data-shop-nft-delivery-wallet]')).to_have_count(0)
   expect(unlinked_checkout.get_by_role('button').last).to_be_enabled(timeout=15000)
   unlinked_checkout.locator('.efhc-shop-modal-close').click()
   report['unlinked_owner_package_checkout']='PASS'
  if picker_case:
   # Verify a regular package offers payment but no NFT delivery selector.
   theme='light' if '-light-' in label else 'dark'
   shop=page.locator('.efhc-shop-site')
   if theme=='light':
    page.locator('[data-shop-theme-toggle]').click()
   expect(shop).to_have_attribute('data-shop-theme',theme)
   package=page.locator('[data-browser-shop-package-slot="10"]')
   expect(package).to_be_enabled(timeout=15000)
   package.click()
   package_checkout=page.locator('[role="dialog"][aria-labelledby="checkoutTitle"]')
   expect(package_checkout).to_be_visible()
   expect(package_checkout.locator('[data-shop-nft-delivery-wallet]')).to_have_count(0)
   expect(page.locator('[data-shop-nft-delivery-wallet-picker]')).to_have_count(0)
   package_checkout.locator('.efhc-shop-modal-close').click()
   expect(package_checkout).to_have_count(0)
   report['no_package_delivery_picker']='PASS'
  selected.click()
  report['selected_click']='PASS'
  number=page.get_by_role('option',name='7351',exact=True)
  number.wait_for(state='visible',timeout=10000)
  assert number.is_enabled()
  report['number_available']='7351'
  anyvip.click()
  checkout=page.locator('[role="dialog"][aria-labelledby="checkoutTitle"]')
  checkout.wait_for(state='visible',timeout=10000)
  report['any_click']='PASS'
  if picker_case:
   # NFT recipient selector retains the approved opaque vertical linked-wallet
   # picker. It is checkout-local delivery only, never payment consent.
   trigger=checkout.locator('button[data-shop-nft-delivery-choice="true"]')
   expect(trigger).to_be_enabled(timeout=15000)
   trigger.click()
   dialog=page.locator('[data-shop-nft-delivery-wallet-picker="true"]')
   expect(dialog).to_be_visible(timeout=15000)
   expect(dialog).to_have_attribute('aria-modal','true')
   rows=dialog.locator('[data-linked-wallet-id]')
   expect(rows).to_have_count(len(fixture_wallets))
   expect(rows.first).to_be_focused()
   expect(rows.first).to_have_attribute('aria-pressed','true')
   if len(fixture_wallets)>1:
    expect(rows.last).to_have_attribute('aria-pressed','false')
   # Compute actual geometry and opacity from the built page.
   measured=dialog.evaluate("""node => {
    const list=node.querySelector('.efhc-shop-wallet-list');
    const bounds=list.getBoundingClientRect();
    const opaque=e=>{
     const s=getComputedStyle(e);
     return s.opacity==='1' && s.backgroundColor.startsWith('rgb(');
    };
    let previous=0;
    const rows=[...list.querySelectorAll('[data-wallet-identity]')].map(e=>{
     const r=e.getBoundingClientRect(), a=e.querySelector('code');
     const range=document.createRange();
     range.selectNodeContents(a);
     const addressFits=[...range.getClientRects()].every(x=>
       x.left>=r.left-1 && x.right<=r.right+1);
     const y=r.top;
     const vertical=y>=previous; previous=r.bottom;
     return {opaque:opaque(e),vertical,addressFits,
       full:Math.abs(r.width-bounds.width)<1,
       address:a.getAttribute('title'),short:a.textContent,
       fits:e.scrollWidth<=e.clientWidth+1};
    });
    const rect=node.getBoundingClientRect();
    const style=getComputedStyle(node);
    return {opaque:opaque(node),rows,
      modalBackground:style.backgroundColor,
      modalImage:style.backgroundImage,modalOpacity:style.opacity,
      modalFits:rect.left>=0 && rect.right<=innerWidth+1 &&
        node.scrollWidth<=node.clientWidth+1};
   }""")
   page.screenshot(path=str(
    report_dir/f'shop-wallet-picker-{label}.png'
   ))
   assert measured['opaque'] and measured['modalFits'],measured
   for index,row in enumerate(measured['rows']):
    assert all(row[k] for k in (
     'opaque','vertical','addressFits','full','fits'
    )),measured
    address=row['address']
    assert re.fullmatch(r'UQ[A-Za-z0-9_-]{46}',address),address
    assert row['short']==address[:6]+'…'+address[-6:],row
    decoded=base64.urlsafe_b64decode(address)
    assert decoded[2:34].hex()==(
      '4'*64 if index==0 else '3'*64
    ),address
   assert 'Полный адрес скрыт' not in dialog.inner_text()
   close=dialog.locator('.efhc-shop-modal-close')
   last_copy=dialog.locator('[data-wallet-address-copy-control]').last
   last_copy.focus()
   page.keyboard.press('Tab')
   expect(close).to_be_focused()
   page.keyboard.press('Shift+Tab')
   expect(last_copy).to_be_focused()
   page.keyboard.press('Escape')
   expect(dialog).to_have_count(0)
   expect(trigger).to_be_focused()
   # Select the nonprimary verified linked wallet (or the only one).
   # This is not a profile primary change or payment request.
   trigger.click()
   expect(rows.first).to_be_focused()
   rows.last.focus()
   page.keyboard.press('Enter')
   expect(dialog).to_have_count(0)
   expect(checkout).to_be_visible()
   displayed=trigger.get_attribute('title')
   assert displayed and trigger.inner_text()==displayed[:6]+'…'+displayed[-6:]
   assert raw_address(displayed)==('0:'+('3'*64) if len(fixture_wallets)>1 else beneficiary_wallet)
   report['nft_delivery_wallet_picker']=measured
   report['keyboard_and_checkout_delivery_selection']='PASS'
  if native_owner_change:
   assert delayed_guest is not None, 'native guest issuance did not start'
   assert exchanged
   assert page.locator('[data-profile-global-id="8000007351"]').count()>0
   delayed_guest.fulfill(status=200,content_type='application/json',headers=native_cors,body=json.dumps({
    'ok':True,'global_id':native_owner,'csrf':'synthetic-csrf','mode':'neon-test','scope':'guest',
    'demo_bearer_token':guest_token,'expires_at_epoch':(datetime.now(timezone.utc)+timedelta(minutes=15)).timestamp(),
    'guest_resume_token':'synthetic-resume-'+('b'*32),
   }))
   # Prove the native event was emitted by real production owner activation,
   # after the Shop handoff and before testing the scoped checkout's continuity.
   page.wait_for_function("key => window.__shopNativeOwnerChanges >= 1 && JSON.parse(sessionStorage.getItem(key) || '{}').owner === '8000007353'",arg=native_cache_key,timeout=15000)
   page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
   report['native_owner_change_event']='PASS'
   expect(checkout).to_be_visible(timeout=5000)
   expect(page.locator('[data-profile-global-id="8000007351"]')).to_be_visible(timeout=15000)
   report['scoped_checkout_survives_native_owner_change']='PASS'
  if reload_review_case:
   pay=checkout.get_by_role('button').last
   expect(pay).to_be_enabled(timeout=15000)
   pay.click()
   official=page.locator('#efhc-wallet-overlay-root').get_by_role('dialog')
   expect(official).to_be_visible(timeout=15000)
   page.reload(wait_until='domcontentloaded')
   expect(checkout).to_be_visible(timeout=20000)
   expect(checkout.locator('[data-shop-nft-delivery-wallet]')).to_be_visible()
   assert not issued and not aborted
   assert page.evaluate("() => window.__shopWalletSimulation.requests.length")==0
   report['unsigned_mobile_review_recovery']='PASS'
  if payment_case:
   phase='first_payment'
   # Pay from the rendered checkout itself. This is the last Button in the
   # production checkout dialog; close/change-wallet controls are separate.
   delivery=checkout.locator('[data-shop-nft-delivery-wallet="true"]')
   expect(delivery).to_be_visible()
   def displayed_address(row):
    address_control=row.locator('[data-shop-nft-delivery-choice], [data-wallet-identity] code[title]')
    expect(address_control).to_have_count(1)
    value=address_control.get_attribute('title')
    assert value is not None,row.inner_text()
    return raw_address(value)
   assert displayed_address(delivery)==beneficiary_wallet
   pay=checkout.get_by_role('button').last
   expect(pay).to_be_enabled(timeout=15000)
   # Await the real standby EventSource response, not a fixed sleep. Otherwise
   # choosing the JS wallet may intentionally abort an unopen QR bridge.
   with page.expect_response(lambda response: urlsplit(response.url).path=='/fixture-bridge/events' and response.status==200,timeout=15000):
    pay.click()
   official=page.locator('#efhc-wallet-overlay-root').get_by_role('dialog')
   expect(official).to_be_visible(timeout=15000)
   page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
   report['synthetic_qr_bridge_open']='PASS'
   # The recommended list may omit an unfamiliar injected registry app;
   # native CI observed precisely the standard View all wallets control.
   tile=official.get_by_text(wallet_name,exact=True).first
   all_wallets=official.get_by_role('button',name='View all wallets',exact=True)
   expect(tile.or_(all_wallets).first).to_be_visible(timeout=15000)
   if not tile.is_visible():
    expect(all_wallets).to_be_visible()
    all_wallets.click()
   expect(tile).to_be_visible(timeout=15000)
   assert any(x['intercepted'] for x in registry_requests),registry_requests
   tile.click()
   # Desktop JS-only metadata should select extension directly. If the SDK
   # exposes an additional commitment button, click the actual rendered control.
   extension=official.get_by_role('button',name=re.compile(r'(?:Browser Extension|Open EFHC CI Wallet.*Extension)',re.I))
   if extension.count() and extension.first.is_visible(): extension.first.click()
   page.wait_for_function("() => window.__shopWalletSimulation.connections === 1",timeout=15000)
   page.wait_for_function("() => window.__shopWalletSimulation.rejected === 1",timeout=20000)
   # Immediate acknowledgement restores the checkout. The retry case proves
   # the exact refusal survives a real reload after the first HTTP 401.
   if retry_case:
    notice=page.locator('[data-shop-rejected-intent="true"]')
    expect(notice).to_be_visible(timeout=15000)
    assert abort_attempts==1 and not aborted, requests
   else:
    page.wait_for_function("() => document.querySelector('[aria-labelledby=checkoutTitle]') !== null",timeout=15000)
    expect(checkout).to_be_visible(timeout=15000)
    expect(checkout.get_by_role('button').last).to_be_enabled(timeout=15000)
   bridge=page.evaluate("() => window.__shopWalletSimulation")
   assert bridge['connections']==1 and bridge['disconnects']==0 and bridge['rejected']==1 and len(bridge['requests'])==1,bridge
   tx=json.loads(bridge['requests'][0]['params'][0])
   assert tx['network']=='-239' and len(tx['messages'])==1 and tx['messages'][0]['amount']=='2000000000',tx
   # Production normalizes raw addresses to friendly TON representation.
   assert raw_address(tx['messages'][0]['address'])==recipient,tx
   assert raw_address(tx['from'])==source and raw_address(tx['from'])!=beneficiary_wallet,tx
   if retry_case:
    page.reload(wait_until='domcontentloaded')
    expect(notice).to_be_visible(timeout=15000)
    notice.get_by_role('button').click()
    expect(notice).to_have_count(0,timeout=15000)
    assert abort_attempts==2 and issued and aborted, requests
    assert page.evaluate("() => window.__shopWalletSimulation.requests.length")==0
    report['explicit_refusal_retry_after_reload']='PASS'
   else:
    assert displayed_address(delivery)==beneficiary_wallet,'delivery address changed with payer'
    payer=checkout.locator('[data-shop-payment-payer-wallet="true"]')
    expect(payer).to_be_visible()
    assert displayed_address(payer)==source
    assert issued and aborted, requests
   if restored_case:
    assert issued and aborted
    # Deliberate new purchase only after exact prior rejection/abort. Keep
    # the wallet's simulated SDK storage, not the old payment command.
    first_intent=intent_id
    intent_id='8352';order_id='8353'
    assert intent_id!=first_intent
    issued=aborted=False;abort_attempts=0
    page.reload(wait_until='domcontentloaded')
    page.wait_for_function("() => window.__shopWalletSimulation.restorations === 1",timeout=20000)
    expect(anyvip).to_be_enabled(timeout=15000)
    anyvip.click()
    expect(checkout).to_be_visible()
    expect(checkout.locator('[data-shop-payment-payer-wallet="true"]')).to_be_visible()
    assert displayed_address(checkout.locator('[data-shop-payment-payer-wallet="true"]'))==source
    second_pay=checkout.get_by_role('button').last
    expect(second_pay).to_be_enabled(timeout=15000)
    second_pay.click()
    page.wait_for_function("() => window.__shopWalletSimulation.rejected === 1",timeout=20000)
    expect(checkout).to_be_visible(timeout=15000)
    second=page.evaluate("() => window.__shopWalletSimulation")
    assert second['connections']==0 and second['restorations']==1 and second['disconnects']==0 and len(second['requests'])==1,second
    assert issued and aborted and abort_attempts==1,requests
    report['restored_wallet_no_reconnect']='PASS'
   if retained_case:
    phase='first_refusal'
    # A real scoped provider-driven Add creates a new, empty connector slot.
    # Do not inject a registry or fake another transport. The old official
    # injected connection remains available through its actual SDK storage.
    assert issued and aborted and abort_attempts==1,requests
    old_title=checkout.locator('#checkoutTitle').inner_text()
    first_writes=[x['url'].split('/shopfront/')[-1] for x in requests if x['method']=='POST']
    assert first_writes==['session/exchange','wallet-proof','wallet-bind','create-intent','intent-abort'],requests
    def assert_unsigned_checkpoint():
     expect(checkout).to_be_visible(timeout=20000)
     expect(checkout.locator('#checkoutTitle')).to_have_text(old_title)
     assert displayed_address(checkout.locator('[data-shop-nft-delivery-wallet="true"]'))==beneficiary_wallet
     expect(checkout.get_by_role('button').last).to_be_enabled(timeout=15000)
     # Let pending UI effects settle; no new payment or proof is consented.
     page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
     assert [x['url'].split('/shopfront/')[-1] for x in requests if x['method']=='POST']==first_writes,requests
     assert page.evaluate("() => Number(localStorage.getItem('fixture.wallet.rpc_count') || 0)")==1
     assert page.evaluate("() => Number(localStorage.getItem('fixture.wallet.disconnect_count') || 0)")==0
     assert page.evaluate("() => window.__shopWalletSimulation.requests.length")==0
    payment_wallets=checkout.locator('[data-shop-payment-wallets="true"]')
    add=payment_wallets.locator(':scope > button')
    expect(add).to_have_count(1)
    expect(add).to_be_enabled(timeout=15000)
    # Official TonConnect UI keeps this modal visible until the user closes
    # it. Prove the modal owns the pointer, then perform the real accessible
    # close action; never bypass SDK overlays or force an underlying click.
    def close_official_refusal():
     action=page.locator('#efhc-wallet-overlay-root [data-tc-actions-modal-container="true"]')
     expect(action.locator('[data-tc-transaction-canceled-modal="true"]')).to_be_visible(timeout=15000)
     close=action.get_by_role('button',name='Close',exact=True)
     expect(close).to_have_count(1)
     expect(close).to_be_visible()
     close.click()
     expect(action).to_be_hidden(timeout=10000)
    refusal=page.locator('#efhc-wallet-overlay-root [data-tc-transaction-canceled-modal="true"]')
    expect(refusal).to_be_visible(timeout=15000)
    try:
     add.click(trial=True,timeout=1000)
    except PlaywrightTimeoutError as e:
     assert 'intercepts pointer events' in str(e),str(e)
    else:
     raise AssertionError('Official refusal overlay did not block the underlying Add action')
    expect(refusal).to_be_visible()
    assert [x['url'].split('/shopfront/')[-1] for x in requests if x['method']=='POST']==first_writes,requests
    close_official_refusal()
    assert [x['url'].split('/shopfront/')[-1] for x in requests if x['method']=='POST']==first_writes,requests
    report['official_refusal_acknowledged_without_overlay_bypass']='PASS'
    first_intent=intent_id
    intent_id='8352';order_id='8353'
    assert intent_id!=first_intent
    issued=aborted=False;abort_attempts=0
    phase='add_navigation'
    with page.expect_navigation(wait_until='domcontentloaded',timeout=20000):
     add.click()
    phase='empty_slot'
    assert_unsigned_checkpoint()
    expect(checkout.locator('[data-shop-payment-payer-wallet="true"] [data-wallet-identity]')).to_have_count(0)
    empty=page.evaluate("() => window.__shopWalletSimulation")
    assert empty['connections']==0 and empty['restorations']==0 and empty['disconnects']==0,empty
    report['retained_add_empty_slot_unsigned_review']='PASS'
    # Choose the prior recorded payer. Its slot selection reloads the actual
    # provider; this click is not replayable payment consent in the new document.
    stored=payment_wallets.locator('[data-wallet-identity]')
    prior=[row for row in stored.all() if raw_address(row.locator('code[title]').get_attribute('title'))==source]
    assert len(prior)==1,'verified payer missing after Add'
    select=prior[0].locator('button[aria-pressed]')
    expect(select).to_be_enabled(timeout=15000)
    phase='select_navigation'
    with page.expect_navigation(wait_until='domcontentloaded',timeout=20000):
     select.click()
    phase='restored_slot'
    page.wait_for_function("() => window.__shopWalletSimulation.restorations === 1",timeout=20000)
    assert_unsigned_checkpoint()
    assert displayed_address(checkout.locator('[data-shop-payment-payer-wallet="true"]'))==source
    expect(payment_wallets.locator('[data-wallet-identity] button[aria-pressed="true"]')).to_have_count(1)
    assert raw_address(payment_wallets.locator('[data-wallet-identity] button[aria-pressed="true"] code[title]').get_attribute('title'))==source
    selected_before_pay=page.evaluate("() => window.__shopWalletSimulation")
    assert selected_before_pay['connections']==0 and selected_before_pay['restorations']==1 and selected_before_pay['disconnects']==0,selected_before_pay
    assert not issued and not aborted,requests
    report['retained_saved_selection_restores_unsigned_payer']='PASS'
    phase='second_payment'
    checkout.get_by_role('button').last.click()
    page.wait_for_function("() => window.__shopWalletSimulation.rejected === 1",timeout=20000)
    expect(checkout).to_be_visible(timeout=15000)
    expect(checkout.get_by_role('button').last).to_be_enabled(timeout=15000)
    second=page.evaluate("() => window.__shopWalletSimulation")
    assert second['connections']==0 and second['restorations']==1 and second['disconnects']==0 and len(second['requests'])==1,second
    second_tx=json.loads(second['requests'][0]['params'][0])
    assert raw_address(second_tx['from'])==source and raw_address(second_tx['messages'][0]['address'])==recipient,second_tx
    assert second_tx['network']=='-239' and second_tx['messages'][0]['amount']=='2000000000',second_tx
    assert issued and aborted and abort_attempts==1,requests
    assert page.evaluate("() => Number(localStorage.getItem('fixture.wallet.rpc_count') || 0)")==2
    assert page.evaluate("() => Number(localStorage.getItem('fixture.wallet.disconnect_count') || 0)")==0
    close_official_refusal()
    report['retained_explicit_pay_exact_previous_address']='PASS'
   report['synthetic_wallet_connect_dispatch_and_refusal']='PASS'
   report['scoped_proof_before_payment']='PASS'
   report['wallet_rpc_count']=len(bridge['requests'])
  page.screenshot(path=str(report_dir/f'shop-ui-{label}.png'),full_page=True)
  # The one-time exchange is the only permitted write: opening either VIP
  # picker must never create an intent, prepayment or purchase.
  writes=[x for x in requests if x['method']!='GET']
  expected_writes=['session/exchange','wallet-proof','wallet-bind','create-intent','intent-abort'] if payment_case else ['session/exchange']
  if reload_review_case: expected_writes.append('wallet-proof')
  if retry_case: expected_writes.append('intent-abort')
  if restored_case or retained_case: expected_writes.extend(['create-intent','intent-abort'])
  assert exchanged and [x['url'].split('/shopfront/')[-1] for x in writes]==expected_writes,requests
  assert all(x['method']=='POST' and not x['native_bearer'] and not x['csrf'] for x in writes),requests
  assert all(x['scoped'] for x in writes[1:]),requests
  assert all(x['scoped'] and not x['native_bearer'] and not x['csrf'] for x in requests if x['method']=='GET'),requests
  assert not any('/checkout-requests/' in x['url'] for x in requests),requests
  assert all(x['method']=='GET' and x['path']=='/fixture-bridge/events' for x in qr_bridge_requests),qr_bridge_requests
  if payment_case:assert qr_bridge_requests and report.get('synthetic_qr_bridge_open')=='PASS',qr_bridge_requests
  report['qr_bridge_requests']=qr_bridge_requests
  report['no_purchase_or_prepayment_request']='PASS' if not payment_case else 'synthetic_only'
  report['requests']=requests;report['pageerrors']=errors;report['registry_requests']=registry_requests
  if errors:
   report['pageerror_evidence']=error_evidence
   report['network_failure_evidence']=network_failures[-40:]
  assert not errors,errors
  report['status']='PASS'
 except Exception as e:
  report.update(status='FAIL',error=f'{type(e).__name__}: {e}',requests=requests,pageerrors=errors,registry_requests=registry_requests,qr_bridge_requests=qr_bridge_requests)
  if errors:
   report['pageerror_evidence']=error_evidence
   report['network_failure_evidence']=network_failures[-40:]
  if payment_case or reload_review_case:
   try:
    report['wallet_counts']=page.evaluate("() => { const {connections,restorations,disconnects,rejected,requests}=window.__shopWalletSimulation; return {connections,restorations,disconnects,rejected,rpc_count:requests.length}; }")
    report['checkout_error']=page.locator('#checkoutError').inner_text(timeout=500) if page.locator('#checkoutError').count() else None
   except Exception:
    pass
 finally:
  context.close()
 return report

result={'synthetic':True,'cases':{}}
try:
 with sync_playwright() as p:
  browser=p.chromium.launch(headless=True,args=['--disable-dev-shm-usage'])
  try:
   cases=[
    ('desktop',1440,1000,False),
    ('android-viewport',412,820,True),
    ('desktop-payment-rejected',1440,1000,False),
    ('desktop-payment-rejected-retry',1440,1000,False),
    ('desktop-payment-rejected-restored',1440,1000,False),
    ('desktop-payment-rejected-retained-selection',1440,1000,False),
    ('mobile-review-reload',390,820,True),
    ('wallet-picker-dark-320-single',320,820,True),
    ('wallet-picker-dark-390-multi',390,820,True),
    ('wallet-picker-light-320-multi',320,820,True),
    ('wallet-picker-light-390-single',390,820,True),
   ]
   for label,width,height,mobile in cases:
    result['cases'][label]=run_case(browser,label,width,height,mobile)
  finally:
   browser.close()
except Exception as e:
 result['error']=str(e)
finally:
 qr_bridge_shutdown.set();httpd.shutdown();httpd.server_close()
 result['status']='PASS' if (len(result['cases'])==11 and
  all(c['status']=='PASS' for c in result['cases'].values())) else 'FAIL'
 (report_dir/'shop-ui.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
 print(json.dumps(result,ensure_ascii=False))
raise SystemExit(0 if result['status']=='PASS' else 1)
