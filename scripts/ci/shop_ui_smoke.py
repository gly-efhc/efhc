import functools,http.server,json,pathlib,threading,os,tempfile
from playwright.sync_api import sync_playwright, expect
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
root=pathlib.Path(tempfile.mkdtemp(prefix='shop-ui-'))
out=pathlib.Path(os.environ['SHOP_EXPORT_DIRECTORY']).resolve()
report_dir=pathlib.Path(os.environ['SHOP_REPORT_DIRECTORY']);report_dir.mkdir(parents=True,exist_ok=True)
link=root/'efhc'
if not link.exists():link.symlink_to(out,target_is_directory=True)
httpd=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(http.server.SimpleHTTPRequestHandler,directory=str(root)))
threading.Thread(target=httpd.serve_forever,daemon=True).start()
origin=f'http://127.0.0.1:{httpd.server_port}'
common=dict(description='Synthetic local fixture',ton_enabled=True,usdt_enabled=True,methods={'TON':{'price':'2.00'},'USDT':{'price':'3.00'}},image_url=None,status='live',action_mode='checkout',delivery_mode='manual',quantity_efhc=None)
items=[dict(common,sku='EFHC_VIP_NFT_ANY',title='EFHC VIP NFT',item_type='NFT_VIP',sort_order=2000),dict(common,sku='EFHC_VIP_NFT_SELECTED_PRICE',title='Selected VIP price',item_type='NFT_VIP_SELECTED_PRICE',sort_order=2010),dict(common,sku='EFHC_VIP_NFT_NUMBER_7351',title='EFHC VIP NFT #7351',item_type='NFT_VIP_NUMBER',sort_order=2100)]
bootstrap=dict(mode='handoff_bound',tg_linked=True,global_id='8000007351',wallet_linked=False,active_wallet_address=None,wallets=[],wallet_sync_required=False,bot_open_url=None,telegram_sync_url=None,wallet_sync_url=None,storefront_mode='browser_shop_mvp',access_mode='telegram_handoff',future_game_entry_enabled=False,available_modules=['catalog','checkout'],flow_truth=None,active_payment=None,intent_history=[])
profile=dict(global_id='8000007351',username='Shop fixture',main_balance='100.00000000',bonus_balance='10.00000000',wallets=[],orders=[],access_mode='telegram_handoff',profile_mode='web_profile',bot_open_url=None,wallet_sync_url=None,telegram_sync_url=None,intent_history=[])
def run_case(browser, label, width, height, mobile=False):
 requests=[];errors=[]
 handoff='synthetic-local-session'
 scope='synthetic-verified-shop-scope-'+label
 exchanged=False
 report={'viewport':f'{width}x{height}','route':'/efhc/browser-shop/','synthetic':True}
 context=browser.new_context(viewport={'width':width,'height':height},is_mobile=mobile,has_touch=mobile,service_workers='block')
 try:
  def route(r):
   nonlocal exchanged
   u=r.request.url;method=r.request.method
   if '/shopfront/' in u:
    path=urlsplit(u).path
    supplied=r.request.headers.get('x-efhc-handoff')
    native_bearer=r.request.headers.get('authorization')
    csrf=r.request.headers.get('x-efhc-test-csrf')
    cors={'Access-Control-Allow-Origin':origin,'Access-Control-Allow-Credentials':'true','Access-Control-Allow-Methods':'GET, POST, OPTIONS','Access-Control-Allow-Headers':'X-EFHC-Handoff, Content-Type'}
    if method=='OPTIONS':
     return r.fulfill(status=204,headers=cors)
    requests.append({'url':u.split('?')[0],'method':method,'scoped':supplied==scope,'native_bearer':bool(native_bearer),'csrf':bool(csrf)})
    if method=='POST' and path.endswith('/shopfront/session/exchange'):
     if exchanged or supplied!=handoff or native_bearer or csrf:
      return r.fulfill(status=401,content_type='application/json',body=json.dumps({'detail':'SHOP_SESSION_INVALID'}),headers=cors)
     exchanged=True
     body={'token':scope,'global_id':profile['global_id'],'expires_at':(datetime.now(timezone.utc)+timedelta(minutes=15)).isoformat()}
    elif method=='GET':
     if not exchanged or supplied!=scope or native_bearer or csrf:
      return r.fulfill(status=401,content_type='application/json',body=json.dumps({'detail':'SHOP_SESSION_INVALID'}),headers=cors)
     if path.endswith('/shopfront/catalog'):body={'items':items}
     elif path.endswith('/shopfront/profile'):body=profile
     elif path.endswith('/shopfront/bootstrap'):body=bootstrap
     else:return r.abort()
    else:return r.abort()
    return r.fulfill(status=200,content_type='application/json',body=json.dumps(body),headers=cors)
   if u.startswith(origin+'/'):return r.continue_()
   return r.abort()
  context.route('**/*',route)
  page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
  response=page.goto(origin+'/efhc/browser-shop/#token='+handoff,wait_until='domcontentloaded')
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
  report['render']='PASS';report['vip_elements']='PASS'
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
  page.screenshot(path=str(report_dir/f'shop-ui-{label}.png'),full_page=True)
  # The one-time exchange is the only permitted write: opening either VIP
  # picker must never create an intent, prepayment or purchase.
  writes=[x for x in requests if x['method']!='GET']
  assert exchanged and len(writes)==1 and writes[0]['method']=='POST' and writes[0]['url'].endswith('/shopfront/session/exchange'),requests
  assert all(x['scoped'] and not x['native_bearer'] and not x['csrf'] for x in requests if x['method']=='GET'),requests
  assert not any('/checkout-requests/' in x['url'] for x in requests),requests
  report['no_purchase_or_prepayment_request']='PASS'
  report['requests']=requests;report['pageerrors']=errors
  assert not errors,errors
  report['status']='PASS'
 except Exception as e:
  report.update(status='FAIL',error=f'{type(e).__name__}: {e}',requests=requests,pageerrors=errors)
 finally:
  context.close()
 return report

result={'synthetic':True,'cases':{}}
try:
 with sync_playwright() as p:
  browser=p.chromium.launch(headless=True,args=['--disable-dev-shm-usage'])
  try:
   for label,width,height,mobile in [('desktop',1440,1000,False),('android-viewport',412,820,True)]:
    result['cases'][label]=run_case(browser,label,width,height,mobile)
  finally:
   browser.close()
except Exception as e:
 result['error']=str(e)
finally:
 httpd.shutdown();httpd.server_close()
 result['status']='PASS' if len(result['cases'])==2 and all(c['status']=='PASS' for c in result['cases'].values()) else 'FAIL'
 (report_dir/'shop-ui.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
 print(json.dumps(result,ensure_ascii=False))
raise SystemExit(0 if result['status']=='PASS' else 1)
