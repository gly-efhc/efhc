import fs from 'node:fs';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';

const source=path.resolve(process.env.REFERENCE_PATH);
const sha=b=>createHash('sha256').update(b).digest('hex');
const raw=fs.readFileSync(source);
if(raw.length!==6403487||sha(raw)!==process.env.REFERENCE_SHA256)throw Error('Frozen standalone reference mismatch');
const out=path.resolve('admin-html-screenshots');
fs.mkdirSync(out,{recursive:true});
const sourceText=raw.toString('utf8');
const needle="  setInterval(()=>{if(route==='/panels')renderPanelsData()},1000);\n})();";
if(sourceText.split(needle).length!==2)throw Error('Exact reference navigation anchor mismatch');
// Add only a local fixture navigation adapter to a runner-only copy. No DOM/CSS,
// business data, source repository, API execution controls or real access are altered.
const adapter="\n  window.__efhcCaptureReference = Object.freeze({"+
" grant:()=>setStandaloneAccessVisibility('admin'),"+
" read:()=>({route,allowed:standaloneIsAdmin()}),"+
" navigate:(target,shop)=>{if(!target.startsWith('/admin'))throw Error('Admin fixture only');if(target==='/admin/shop'){standaloneAdminShopModule=shop||'catalog';if(standaloneAdminShopModule==='catalog')standaloneAdminShopView='products';}standaloneNavigate(target,{replace:true});return route;},"+
" user:(tab)=>{if(!['profile','funds','history','providers'].includes(tab))throw Error('unknown fixture tab');const id=standaloneAdminFixture.usersById[STANDALONE_GLOBAL_ID]?STANDALONE_GLOBAL_ID:standaloneAdminFixture.users[0]?.global_id;if(!id)throw Error('Fixture has no user');standaloneAdminSelectedGlobalId=id;standaloneRememberAdminUser(id);standaloneAdminUserTab=tab;standaloneAdminHistoryLimit=20;renderAdminUsersPage();standaloneScrollTop();return tab;},"+
" decision:()=>{const row=document.querySelector('#adminWithdrawList [data-admin-withdraw-select]');if(!row)throw Error('No fixture withdrawal');row.click();return !document.getElementById('adminWithdrawDecisionOverlay').hidden;}"+
" });\n";
const temp=path.join(process.env.RUNNER_TEMP,'admin-reference-visual.html');
const instrumented=sourceText.replace(needle,needle.replace('\n})();',adapter+'})();'));
fs.writeFileSync(temp,instrumented);
const routes=[
 ['/admin','ADM-00'],['/admin/users','ADM-01'],['/admin/user-history','ADM-01'],
 ['/admin/bank','ADM-02'],['/admin/withdrawals','ADM-03'],['/admin/bonuses','ADM-04'],
 ['/admin/shop','ADM-05'],['/admin/tasks','ADM-06'],['/admin/reports','ADM-07'],
 ['/admin/logs','ADM-07'],['/admin/referrals','ADM-08'],['/admin/panels','ADM-09'],
 ['/admin/hub','ADM-10'],['/admin/vip-nft','ADM-11'],['/admin/efhc-deposits','ADM-12'],
 ['/admin/ads','ADM-13'],['/admin/sale-packages','ADM-14'],['/admin/system','ADM-15'],
 ['/admin/diagnostics','ADM-15'],['/admin/api-workbench','ADM-16'],['/admin/emergency','ADM-19']
];
const targets=routes.map(([route,marker])=>({route,marker,name:route==='/admin'?'home':route==='/admin/user-history'?'user-history-alias':route==='/admin/logs'?'logs-alias':route.split('/').at(-1),...(route==='/admin/user-history'?{tab:'history'}:{})}));
for(const tab of ['profile','funds','history','providers'])targets.push({route:'/admin/users',marker:'ADM-01',name:'user-'+tab,tab});
targets.push({route:'/admin/shop',marker:'ADM-05',name:'shop-orders',shop:'orders'});
targets.push({route:'/admin/withdrawals',marker:'ADM-03',name:'withdrawal-decision',decision:true});
const record={schema:'efhc-admin-html-reference-capture',reference:{path:process.env.REFERENCE_PATH,bytes:raw.length,sha256:sha(raw),instrumented_sha256:sha(Buffer.from(instrumented)),instrumentation:'local fixture route/tab navigation only; original markup, CSS, and simulation data retained'},source_git_sha:process.env.GITHUB_SHA,viewport:{width:410,height:910,device_scale_factor:2},routes_expected:21,markers_expected:18,targets:[],status:'IN_PROGRESS'};
function persist(){fs.writeFileSync(path.join(out,'manifest.json'),JSON.stringify(record,null,2)+'\n');}
persist();
const browser=process.env.CHROME_BIN,port=19273;
const chrome=spawn(browser,['--headless=new','--no-sandbox','--disable-dev-shm-usage','--disable-gpu','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost','--remote-debugging-port='+port,'--remote-allow-origins=*','--user-data-dir='+path.join(process.env.RUNNER_TEMP,'admin-reference-chrome'),'about:blank'],{stdio:'ignore'});
let socket;let id=0;const pending=new Map();let failed=0;
const endpoint=async p=>{const r=await fetch('http://127.0.0.1:'+port+p,{signal:AbortSignal.timeout(2000)});if(!r.ok)throw Error('DevTools HTTP '+r.status);return r.json()};
const send=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;const tm=setTimeout(()=>{pending.delete(n);reject(Error('CDP timeout '+method))},25000);pending.set(n,{resolve:x=>{clearTimeout(tm);resolve(x)},reject:e=>{clearTimeout(tm);reject(e)}});socket.send(JSON.stringify({id:n,method,params}));});
async function js(expression){const v=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(v.exceptionDetails)throw Error(v.exceptionDetails.exception?.description||v.exceptionDetails.text||'fixture error');return v.result?.value;}
async function waitFor(check,ms=12000){const start=Date.now();while(Date.now()-start<ms){if(await js(check))return;await delay(200);}throw Error('Reference state not ready');}
async function snapshot(name,scroll){const r=await send('Page.captureScreenshot',{format:'png',fromSurface:true,captureBeyondViewport:false});const b=Buffer.from(r.data,'base64');if(b.length<1800)throw Error('Blank screenshot');const filename=name+'-'+String(scroll.index).padStart(2,'0')+'.png';fs.writeFileSync(path.join(out,filename),b);return {file:filename,bytes:b.length,sha256:sha(b),scroll};}
function validateRoute(t){return t.route==='/admin/user-history'?'/admin/users':t.route==='/admin/logs'?'/admin/reports':t.route;}
const scSelector='.unified-shell .efhc-main.unified-pages';
const resetScroll="(()=>{window.scrollTo(0,0);const e=document.querySelector("+JSON.stringify(scSelector)+");if(!e)throw Error('Canonical shell missing');e.scrollTop=0;return true;})()";
function scrollProbe(marker){
  return "(()=>{const marker="+JSON.stringify(marker)+";const e=document.querySelector("+JSON.stringify(scSelector)+");if(!e)throw Error('Canonical shell missing');const visible=x=>x&&!x.hidden&&!x.closest('[hidden]')&&x.getClientRects().length>0&&getComputedStyle(x).visibility!=='hidden';const root=[...e.querySelectorAll('[data-admin-page-marker]')].find(x=>x.dataset.adminPageMarker===marker&&visible(x));if(!root)throw Error('Active Admin marker outside canonical shell');const r=root.getBoundingClientRect(),s=e.getBoundingClientRect();if(r.top>=s.bottom||r.bottom<=s.top)throw Error('Active Admin route outside viewport at reset');window.__refScroll=e;return {height:e.clientHeight,max:Math.max(0,Math.min(e.scrollHeight-e.clientHeight,Math.ceil(r.bottom-s.bottom+e.scrollTop))),selector:"+JSON.stringify(scSelector)+",route_id:root.id,marker,route_top:r.top,viewport_top:s.top,document_scroll:window.scrollY};})()";
}
try{
 let target;for(let n=0;n<40;n++){try{target=(await endpoint('/json/list')).find(v=>v.type==='page');if(target)break;}catch{}await delay(250)}if(!target?.webSocketDebuggerUrl)throw Error('Chrome unavailable');
 socket=new WebSocket(target.webSocketDebuggerUrl);
 await new Promise((res,rej)=>{const tm=setTimeout(()=>rej(Error('CDP websocket timeout')),5000);socket.addEventListener('open',()=>{clearTimeout(tm);res()},{once:true});socket.addEventListener('error',()=>{clearTimeout(tm);rej(Error('CDP websocket error'))},{once:true});});
 socket.addEventListener('message',event=>{const m=JSON.parse(String(event.data));if(!m.id)return;const p=pending.get(m.id);if(!p)return;pending.delete(m.id);if(m.error)p.reject(Error(m.error.message));else p.resolve(m.result||{});});
 await send('Page.enable');await send('Runtime.enable');await send('Network.enable');
 await send('Network.setBlockedURLs',{urls:['http://*','https://*','ws://*','wss://*']});
 await send('Emulation.setDeviceMetricsOverride',{width:410,height:910,deviceScaleFactor:2,mobile:true,screenWidth:410,screenHeight:910});
 await send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:5});
 await send('Page.navigate',{url:pathToFileURL(temp).href});
 await waitFor('Boolean(window.__efhcCaptureReference)');
 await waitFor('!document.getElementById("efhcOwner0562Splash")',15000);
 if(!await js('window.__efhcCaptureReference.grant()'))throw Error('Standalone fixture Admin role unavailable');
 for(const t of targets){
  const row={...t,expected_route:validateRoute(t),screenshots:[],status:'PENDING'};record.targets.push(row);
  try{
   await js(resetScroll);
   await js('window.__efhcCaptureReference.navigate('+JSON.stringify(t.route)+','+JSON.stringify(t.shop||'catalog')+')');
   await waitFor('window.__efhcCaptureReference.read().allowed && window.__efhcCaptureReference.read().route === '+JSON.stringify(row.expected_route));
   if(t.route==='/admin/users'||t.route==='/admin/user-history') await js('window.__efhcCaptureReference.user('+JSON.stringify(t.tab||'profile')+')');
   await waitFor('Array.from(document.querySelectorAll("[data-admin-page-marker]")).some(e=>e.getAttribute("data-admin-page-marker")==='+JSON.stringify(t.marker)+'&&!e.hidden&&e.getClientRects().length>0)');
   await js(resetScroll);await delay(220);
   row.scroll_target=await js(scrollProbe(t.marker));
   if(t.decision){if(!await js('window.__efhcCaptureReference.decision()'))throw Error('Fixture decision modal not visible');await waitFor("(()=>{const e=document.getElementById('adminWithdrawDecisionOverlay');return e&&!e.hidden&&e.getBoundingClientRect().height>0;})()");}
   await delay(100);
   const max=row.scroll_target.max,step=Math.max(180,Math.floor(row.scroll_target.height*.77));
   const points=t.decision?[0]:[0];
   if(!t.decision&&max>30){for(let pos=step;pos<max&&points.length<5;pos+=step)points.push(pos);if(points.at(-1)!==max)points.push(max);}
   row.full_scroll_sampled=max<=step*5||t.decision;
   for(let k=0;k<points.length;k++){const y=await js('window.__refScroll.scrollTop='+Math.round(points[k])+';window.__refScroll.scrollTop');await delay(130);row.screenshots.push(await snapshot(t.name,{index:k,position:y,max}));}
   row.status='PASS'; console.log('REFERENCE_CAPTURE_PASS',t.name,t.marker,row.screenshots.length);
  }catch(e){row.status='FAIL';row.error=String(e.message||e);failed++;console.error('REFERENCE_CAPTURE_FAIL',t.name,row.error);}
  persist();
 }
 const names=record.targets.flatMap(r=>r.screenshots.map(s=>s.file));if(new Set(names).size!==names.length)throw Error('Duplicate capture filenames');
 record.status=failed?'PARTIAL':'PASS';record.coverage={targets:targets.length,passed:targets.length-failed,failed,screenshots:record.targets.reduce((n,r)=>n+r.screenshots.length,0),unique_markers:[...new Set(record.targets.filter(r=>r.status==='PASS').map(r=>r.marker))].length};persist();
 console.log('REFERENCE_CAPTURE_RESULT='+JSON.stringify(record.coverage));
 if(failed)process.exitCode=1;
}catch(e){record.status='FAIL';record.error=String(e.message||e);persist();throw e;}
finally{try{socket?.close()}catch{}chrome.kill('SIGTERM');}
