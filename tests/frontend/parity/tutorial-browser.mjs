import {localPagesBase} from './pages-base.mjs';
import {settingsStorageKey} from './storage-contract.mjs';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {createRequire} from 'node:module';
const {chromium}=createRequire(process.env.EFHC_BROWSER_TOOLS||new URL('../../../frontend/package.json',import.meta.url))('playwright-core');
const base=localPagesBase();
const contract=JSON.parse(await fs.readFile(new URL('./source-interface-contract.json',import.meta.url)));
const steps=["welcome","profile","name","photo","globalId","settings","templates","balance","balanceDetails","mainBalance","bonusBalance","panelsNav","panelPurpose","tasksNav","tasks","referralsNav","referrals","socialInvite","myReferrals","walletNav","wallet","deposit","hub","activ","vip","portfolio","activePanels","archivePanels","energyNav","energy","level","exchangeNav","exchange","exchangeMax","exchangeSubmit","withdrawNav","withdraw","withdrawSubmit","requests","history","ranks","faqNav","faqHelp","finish"];
const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/chromium',args:['--no-sandbox','--disable-dev-shm-usage']});
const context=await browser.newContext({viewport:{width:320,height:580},serviceWorkers:'block'});
const page=await context.newPage(),attempts=[],errors=[],visited=[],localeVisits=[];
page.on('pageerror',error=>errors.push(error.message));
await context.route('**/*',route=>{
 const request=route.request();const url=new URL(request.url());
 if(['POST','PATCH','PUT','DELETE'].includes(request.method())&&/\/(deposit|withdraw|exchange|wallet|payment|shop|panels|profile)(\/|$)/.test(url.pathname))attempts.push(request.method()+' '+url.pathname);
 return url.origin===new URL(base).origin&&['GET','HEAD','OPTIONS'].includes(request.method())?route.continue():route.abort();
});
await context.addInitScript(({defaults,key})=>{
 if(!localStorage.getItem(key))localStorage.setItem(key,JSON.stringify({lang:'ru',interface_settings_version:4,color_theme_id:'CT-01',interface_variants:defaults,music_enabled:false}));
},{defaults:contract.DEFAULTS,key:settingsStorageKey});
try{
 await page.goto(base+'faq/');
 const launch=page.locator('[data-tutorial-launch="faq"]');
 await launch.waitFor({state:'visible'});
 await page.waitForFunction(()=>document.documentElement.dataset.efhcShell==='ready'&&[...document.querySelectorAll('[data-tutorial-launch="faq"]')].some(button=>!button.disabled),null,{timeout:20000});
 assert.equal(await launch.evaluate(el=>el.closest('[data-faq-index-position="0"]')!==null),true,'FAQ position zero');
 await launch.click();
 for(const step of steps){
  const overlay=page.locator('[data-tutorial-active="'+step+'"]');
  await overlay.waitFor({state:'visible',timeout:20000}).catch(async error=>{console.error('TUTORIAL_STEP_NOT_VISIBLE',step,await page.evaluate(()=>({route:location.pathname,shell:document.documentElement.dataset.efhcShell,blocker:!!document.querySelector('[data-user-overlay-blocked="true"]'),active:document.querySelector('[data-tutorial-active]')?.getAttribute('data-tutorial-active')??null,launchDisabled:document.querySelector('[data-tutorial-launch]')?.disabled??null})));throw error});
  const dialog=overlay.getByRole('dialog');
  await dialog.waitFor({state:'visible'});
  const nextName=step==='welcome'?'Начать обучение':step==='finish'?'Завершить':'Далее';
  const next=dialog.getByRole('button',{name:nextName,exact:true});
  await next.waitFor({state:'visible'});
  await page.waitForFunction(name=>{const e=[...document.querySelectorAll('[data-tutorial-active] button')].find(b=>b.textContent?.trim()===name);return !!e&&!e.disabled},nextName,{timeout:15000});
  const geo=await dialog.evaluate(el=>{const r=el.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:window.visualViewport?.width??innerWidth,height:window.visualViewport?.height??innerHeight}});
  assert.ok(geo.left>=-1&&geo.top>=-1&&geo.right<=geo.width+1&&geo.bottom<=geo.height+1,step+' callout clipped '+JSON.stringify(geo));
  if(step==='welcome'){
   const picker=dialog.locator('.efhc-compact-language-picker_button');
   assert.equal(await picker.count(),1,'every launch offers language selection');
   const expectedBg=await dialog.evaluate(el=>getComputedStyle(el).backgroundColor);
   assert.equal(await picker.evaluate(el=>getComputedStyle(el).backgroundColor),expectedBg,'language trigger canonical surface');
   await picker.click();
   const list=page.locator('[role="listbox"]');
   assert.equal(await list.evaluate(el=>getComputedStyle(el).backgroundColor),expectedBg,'language menu canonical surface');
   const editions=["en","da","nl","fil","fr","de","hi","id","it","ja","ko","ms","pl","pt-PT","pt-BR","es","sw","th","tr","uk","vi","ru"];
   assert.deepEqual((await list.locator('[role="option"]').evaluateAll(els=>els.map(el=>el.getAttribute('data-locale')))).sort(),[...editions].sort());
   for(const [index,edition] of editions.entries()){
    if(index>0)await picker.click();
    await page.locator('[role="option"][data-locale="'+edition+'"]').click();
    const translated=JSON.parse(await fs.readFile(new URL(edition==="ru"?"../../../frontend/src/features/tutorial/tutorial-russian-copy.json":"../../../frontend/src/features/tutorial/guided-copy/"+edition+".json",import.meta.url),"utf8"));
    const localized=page.locator('[data-tutorial-active="welcome"][lang="'+edition+'"]');
    await localized.waitFor({state:'visible'});
    await page.waitForFunction(({body,edition})=>document.querySelector('[data-tutorial-active="welcome"][lang="'+edition+'"] [role="dialog"] p')?.textContent===body,{body:translated.steps.welcome.body,edition},{timeout:20000});
    assert.ok((await localized.getByRole('dialog').innerText()).includes(translated.steps.welcome.title),edition+' real translated title');
    assert.ok((await localized.getByRole('dialog').innerText()).includes('1/44'),edition+' common 44-step count');
    await localized.getByRole('button',{name:translated.controls.start,exact:true}).waitFor({state:'visible'});
    localeVisits.push(edition);
    if(edition==="en"){
     await localized.getByRole('button',{name:translated.controls.start,exact:true}).click();
     const profile=page.locator('[data-tutorial-active="profile"][lang="en"]');
     await profile.waitFor({state:'visible'});
     assert.ok((await profile.getByRole('dialog').innerText()).includes('2/44'));
     assert.ok((await profile.getByRole('dialog').innerText()).includes(translated.steps.profile.body));
     await profile.getByRole('button',{name:translated.controls.back,exact:true}).click();
     await localized.waitFor({state:'visible'});
    }
   }
   assert.deepEqual(localeVisits,editions);
  }
  if(step==='profile'){
   // No automatic transition, even after the previous 10-second interval.
   await page.waitForTimeout(10500);
   assert.equal(await overlay.isVisible(),true,'manual tour must not advance by time');
   assert.equal(await dialog.getByRole('button',{name:'Прервать',exact:true}).count(),1);
   assert.equal(await dialog.getByRole('button',{name:'Пауза',exact:true}).count(),0);
   await page.mouse.click(2,2);
   await page.locator('[data-tutorial-active="name"]').waitFor({state:'visible',timeout:15000});
   await page.locator('[data-tutorial-active="name"]').getByRole('button',{name:'Назад',exact:true}).click();
   await overlay.waitFor({state:'visible'});
  }
  if(['activ','vip'].includes(step)){
   const mark=overlay.locator('[data-tutorial-highlight="'+step+'"]');await mark.waitFor({state:'visible'});
   assert.equal(await mark.evaluate(el=>getComputedStyle(el).borderTopWidth),'0px',step+' status without frame');
   await page.locator('[data-header-theme-owned="statuses"] [data-status="'+step+'"][data-active="true"]').waitFor({state:"visible"});
  }
  if(['panelPurpose','energy','faqHelp','level'].includes(step)){
   const sel={panelPurpose:'[data-panel-activation-cta="100-efhc"]',energy:'.efhc-energy-stage',faqHelp:'.efhc-faq-search-control > div:first-child',level:'.efhc-energy-progress-track[data-progress-canon="true"]'}[step];
   const target=page.locator(sel).first();await target.waitFor({state:'visible'});
   const marker=overlay.locator('[data-tutorial-highlight="'+step+'"]');await marker.waitFor({state:'visible'});
   const geometry=await target.evaluate((el,s)=>{const r=el.getBoundingClientRect(),end=null;const v=window.visualViewport;return {radius:getComputedStyle(el).borderRadius,left:Math.max(v?.offsetLeft??0,Math.min(r.left,end?.left??r.left)),right:Math.min((v?.offsetLeft??0)+(v?.width??innerWidth),Math.max(r.right,end?.right??r.right)),top:Math.max(v?.offsetTop??0,Math.min(r.top,end?.top??r.top)),bottom:Math.min((v?.offsetTop??0)+(v?.height??innerHeight),Math.max(r.bottom,end?.bottom??r.bottom))}},step);
   const actual=await marker.evaluate(el=>{const r=el.getBoundingClientRect();return {radius:getComputedStyle(el).borderRadius,left:r.left,right:r.right,top:r.top,bottom:r.bottom}});
   for(const edge of ['left','right','top','bottom'])assert.ok(Math.abs(geometry[edge]-actual[edge])<=2,step+' '+edge+' '+JSON.stringify({geometry,actual}));
   assert.equal(actual.radius,geometry.radius,step+' matches frame');
  }
  if(['socialInvite','history'].includes(step)){
   const marks=overlay.locator('[data-tutorial-highlight-part]');
   await marks.first().waitFor({state:'visible'});
   assert.ok(await marks.count()>=2,step+' separate contours');
   const selector=step==='history'?'[data-profile-tab="history"],[data-history-filters="bank-pages"] [data-history-filter]':'[data-referral-share-grid="social"] [data-referral-action="share-link"]';
   const targets=await page.locator(selector).evaluateAll(els=>els.map(el=>{const r=el.getBoundingClientRect(),v=window.visualViewport;return {left:Math.max(v?.offsetLeft??0,r.left),top:Math.max(v?.offsetTop??0,r.top),right:Math.min((v?.offsetLeft??0)+(v?.width??innerWidth),r.right),bottom:Math.min((v?.offsetTop??0)+(v?.height??innerHeight),r.bottom),radius:getComputedStyle(el).borderRadius}}).filter(r=>r.right>r.left&&r.bottom>r.top));
   const actual=await marks.evaluateAll(els=>els.map(el=>{const r=el.getBoundingClientRect();return {left:r.left,top:r.top,right:r.right,bottom:r.bottom,radius:getComputedStyle(el).borderRadius}}));
   assert.equal(actual.length,targets.length,step+' all visible controls');
   for(const expected of targets)assert.ok(actual.some(x=>x.radius===expected.radius&&['left','top','right','bottom'].every(k=>Math.abs(x[k]-expected[k])<=2)),step+' correct separate contour');
  }
  if(['name','photo','globalId'].includes(step)){
   const selector=step==='name'?'[data-tutorial-username-preview="true"] input':step==='photo'?'[data-profile-avatar-entry="settings"]':'[data-tutorial-global-id-label="true"]';
   const target=page.locator(selector).first();
   await target.waitFor({state:'visible'});
   const mark=overlay.locator('[data-tutorial-highlight="'+step+'"]');
   await mark.waitFor({state:'visible',timeout:10000});
   const expected=await target.evaluate(el=>({radius:getComputedStyle(el).borderRadius,width:el.getBoundingClientRect().width,height:el.getBoundingClientRect().height,text:el.textContent?.trim()}));
   const actual=await mark.evaluate(el=>({radius:getComputedStyle(el).borderRadius,width:el.getBoundingClientRect().width,height:el.getBoundingClientRect().height}));
   assert.equal(actual.radius,expected.radius,step+' follows the real target contour');
   assert.ok(Math.abs(actual.width-expected.width)<=1,step+' focus width');
   if(step==='name')assert.ok(await target.evaluate(el=>el.disabled&&el.readOnly),'username preview is inert');
   if(step==='globalId'){
    assert.equal(expected.text,'Global ID');
    assert.equal(await mark.evaluate(el=>getComputedStyle(el).borderTopWidth),'0px');
    assert.equal(await target.evaluate(el=>getComputedStyle(el).fontWeight),'700');
    assert.ok(Math.abs(actual.height-expected.height-8)<=1,'Global ID only label with vertical breathing room');
   }
  }
  if(step==='activePanels'||step==='archivePanels'){
   const tab=step==='activePanels'?'active':'archive';
   await page.locator('[data-panels-tab-button="'+tab+'"][data-active="true"]').waitFor({state:'visible'});
  }
  if(step==='templates'){
   const preview=page.locator('.efhc-interface-customization-button');
   await preview.waitFor({state:'visible'});
   await page.waitForFunction((selector)=>[...document.querySelectorAll(selector)].some(button=>button.disabled&&button.getBoundingClientRect().width>0&&button.getBoundingClientRect().height>0),'.efhc-interface-customization-button',{timeout:10000});
   assert.equal(await preview.isDisabled(),true,step+' read-only preview');
   assert.match(await dialog.innerText(),/⚙️.*🌐.*✓/s);
  }
  if(['panelsNav','tasksNav','referralsNav','activePanels','archivePanels','exchangeMax','exchangeSubmit','withdrawSubmit','hub','walletNav','faqNav'].includes(step))await overlay.locator('[data-tutorial-highlight="'+step+'"]').waitFor({state:'visible',timeout:10000});
  visited.push(step);await next.click();
 }
 await page.waitForFunction(()=>!document.querySelector('[data-tutorial-active]'));
 assert.deepEqual(visited,steps);
 await page.locator('.efhc-energy-stage_body').waitFor({state:'visible'});
 assert.deepEqual(attempts,[],'tutorial must not trigger user/financial mutations');
 assert.deepEqual(errors,[],'tutorial runtime exceptions');
 console.log('TUTORIAL_RENDERED_READ_ONLY=PASS '+visited.length+' steps; '+localeVisits.length+' effective editions rendered; narrow visual viewport; FAQ replay');
 // New isolated TEST visitor: actual guest bootstrap, automatic guided welcome,
 // one step forward and cancel; the full 44-step controls were exercised above.
 const guest=await browser.newContext({viewport:{width:390,height:844},locale:"ru-RU",serviceWorkers:"block"});
 try {
   const origin=new URL(base).origin;
   let issued=0, authenticatedReads=0;
   const fixtureBearer="synthetic_guest_tutorial_not_a_real_credential_abcdef";
   await guest.addInitScript(({defaults,key})=>{if(!localStorage.getItem(key))localStorage.setItem(key,JSON.stringify({lang:"ru",interface_settings_version:4,color_theme_id:"CT-01",interface_variants:defaults,music_enabled:false}));},{defaults:contract.DEFAULTS,key:settingsStorageKey});
   await guest.route('**/*',async route=>{
     const req=route.request(),url=new URL(req.url());
     if(url.origin===origin)return route.continue();
     const headers={"Access-Control-Allow-Origin":origin,"Access-Control-Allow-Credentials":"true","Access-Control-Allow-Methods":"GET,POST,OPTIONS","Access-Control-Allow-Headers":req.headers()["access-control-request-headers"]||"Authorization,Content-Type"};
     if(req.method()==="OPTIONS")return route.fulfill({status:204,headers});
     let body;
     if(url.pathname.endsWith("/staging/guest")&&req.method()==="POST"){issued++;body={
       ok:true,global_id:"0000019999",csrf:"guest-fixture",scope:"guest",mode:"test",
       demo_bearer_token:fixtureBearer,
       expires_at_epoch:Math.floor(Date.now()/1000)+3600,guest_resume_token:"guest_fixture_resume_token_not_real_abcdef",
     };}
     else if(url.pathname.endsWith("/auth/session")){
       if(req.headers().authorization!==`Bearer ${fixtureBearer}`)return route.fulfill({status:401,headers,contentType:"application/json",body:"{}"});
       authenticatedReads++;body={global_id:"0000019999",provider:"demo_guest",roles:[]};
     }
     else if(url.pathname.endsWith("/staging/session"))body={ok:true,global_id:"0000019999",csrf:"guest-fixture",scope:"guest"};
     else if(url.pathname.endsWith("/wallets/me"))body={is_connected:false,wallets:[]};
     else return route.fulfill({status:503,headers,contentType:"application/json",body:"{}"});
     return route.fulfill({status:200,headers,contentType:"application/json",body:JSON.stringify(body)});
   });
   const newcomer=await guest.newPage();
   await newcomer.goto(base,{waitUntil:"domcontentloaded"});
   const welcome=newcomer.locator('[data-tutorial-active="welcome"]');
   await welcome.waitFor({state:"visible",timeout:30000}).catch(async error=>{console.error("TEST_GUEST_TUTORIAL_NOT_VISIBLE",{issued,authenticatedReads,state:await newcomer.evaluate(()=>({path:location.pathname,shell:document.documentElement.dataset.efhcShell,active:document.querySelector("[data-tutorial-active]")?.getAttribute("data-tutorial-active")}))});throw error;});
   assert.ok(issued>=1&&authenticatedReads>=1,"guest bootstrap must actually issue and verify a credential");
   assert.match(await welcome.innerText(),/1\/44/);
   // New visitors may inherit any browser language. Select Russian through the
   // same visible first-step picker before asserting the Russian action label.
   const guestLanguage=welcome.locator(".efhc-compact-language-picker_button");
   await guestLanguage.click();
   await newcomer.locator('[role="option"][data-locale="ru"]').click();
   const localizedGuest=newcomer.locator('[data-tutorial-active="welcome"][lang="ru"]');
   await localizedGuest.waitFor({state:"visible"});
   assert.equal(await newcomer.locator('[role="listbox"]').count(),0,"language selection closes picker");
   const guideButton=localizedGuest.getByRole("button",{name:"Начать обучение",exact:true});
   await guideButton.click().catch(async error=>{console.error("TEST_GUEST_START_NOT_AVAILABLE",await localizedGuest.getByRole("dialog").innerText());throw error;});
   const second=newcomer.locator('[data-tutorial-active="profile"]');
   await second.waitFor({state:"visible"});
   await second.getByRole("button",{name:"Прервать",exact:true}).click();
   await second.waitFor({state:"hidden"});
   assert.equal(await newcomer.evaluate(()=>localStorage.getItem("efhc.tutorial.guest.completed")),"1");
   await newcomer.goto(base,{waitUntil:"domcontentloaded"});
   await newcomer.waitForFunction(()=>document.documentElement.dataset.efhcShell==="ready",null,{timeout:30000});
   assert.equal(await newcomer.locator("[data-tutorial-active]").count(),0);
   console.log("TUTORIAL_TEST_GUEST_FULL_AUTO_WELCOME_PASS");
 } finally { await guest.close(); }

}finally{
 if(process.env.EFHC_PARITY_ARTIFACTS){await fs.mkdir(process.env.EFHC_PARITY_ARTIFACTS,{recursive:true});await fs.writeFile(process.env.EFHC_PARITY_ARTIFACTS+'/tutorial-rendered-review.json',JSON.stringify({visited,localeVisits,attempts,errors},null,2)+'\n')}
 await browser.close();
}
