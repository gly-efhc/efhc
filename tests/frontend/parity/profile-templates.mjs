/** OWNER-approved Profile template layout and interaction checks.
 * Isolated synthetic session and cached snapshot only; no real account or network writes. */
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {userCacheStorageKey,sourceStorageKey} from './storage-contract.mjs';
const canon=JSON.parse(await fs.readFile(new URL('./source-interface-contract.json',import.meta.url)));
const authKey=sourceStorageKey('../../../frontend/src/lib/auth-session.ts','STORAGE_KEY');
const owner='0000000042',name='EFHC Profile',total='12345.12345678';
const snapshot={
 profile:{global_id:owner,username:name,is_vip:true,has_activ:true,main_balance:'100.00000000',
   bonus_balance:'0.00000000',available_kwh:'0.00000000',total_generated_kwh:total,
   gen_per_sec_base:'0.00000692',gen_per_sec_vip:'0.00000741'},
 panels:{active_count:0,total_generated_by_panels:'0.00000000',nearest_expire_at:null},
 exchange_preview:{ok:true,available_kwh:'0.00000000',max_exchangeable_kwh:'0.00000000',rate_kwh_to_efhc:'1.00000000',detail:''},
 meta:{server_now_iso:'2026-12-27T00:00:00Z',gen_per_sec_effective:'0.00000000',next_scheduler_eta_sec:0,fallback_task_id:null},
};
async function fixture({browser,base,settingsKey},fn){
 const ctx=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:'block'});
 const origin=new URL(base).origin;
 try{
  await ctx.route('**/*',async r=>{
   const req=r.request(),url=new URL(req.url());
   if(url.origin===origin)return r.continue();
   const headers={'Access-Control-Allow-Origin':origin,'Access-Control-Allow-Credentials':'true','Access-Control-Allow-Methods':'GET,POST,OPTIONS','Access-Control-Allow-Headers':req.headers()['access-control-request-headers']||'Authorization,Content-Type'};
   if(req.method()==='OPTIONS')return r.fulfill({status:204,headers});
   let body,status=200;
   if(url.pathname.endsWith('/auth/session')&&req.method()==='GET')body={global_id:owner,provider:'telegram',roles:[]};
   else if(url.pathname.endsWith('/profile/avatar/username')&&req.method()==='GET')body={global_id:owner,username:name};
   else if(url.pathname.endsWith('/sync/me')&&req.method()==='POST')body=snapshot;
   else {status=503;body={};}
   return r.fulfill({status,headers,contentType:'application/json',body:JSON.stringify(body)});
  });
  await ctx.addInitScript(({owner,settingsKey,cacheKey,authKey,snapshot,defaults})=>{
   const requested=window.name ? JSON.parse(window.name) : null;
   const selection=requested?.pm||'PM-01';
   const ct=requested?.ct||'CT-03';
   const prefs=JSON.stringify({settings_owner:owner,interface_settings_version:4,rank_catalog_revision:2,lang:'ru',
      color_theme_id:ct,interface_variants:{...defaults,PM:selection},music_enabled:false});
   for(const key of [settingsKey,'EFHC_DEVICE_VIEW_PREFERENCES']){
    if(requested||!localStorage.getItem(key))localStorage.setItem(key,prefs);
   }
   if(requested||!sessionStorage.getItem(settingsKey))sessionStorage.setItem(settingsKey,prefs);
   sessionStorage.setItem(authKey,JSON.stringify({access_token:'local_fixture_token_not_a_real_credential_abcdef',token_type:'Bearer',expires_at:new Date(Date.now()+3600000).toISOString()}));
   const stored=JSON.stringify({owner,lastHumanVisitAt:Date.now(),entries:[{key:['syncSnapshot',owner],data:snapshot,updatedAt:Date.now()}]});
   sessionStorage.setItem('efhc:resolved-display-owner',JSON.stringify({global_id:owner,principal:'browser'}));
   sessionStorage.setItem(cacheKey,stored);localStorage.setItem(cacheKey+':'+owner,stored);
  },{owner,settingsKey,cacheKey:userCacheStorageKey,authKey,snapshot,defaults:canon.DEFAULTS});
  const page=await ctx.newPage();
  page.setDefaultTimeout(16000);
  await page.goto(base+'web-profile/',{waitUntil:'domcontentloaded',timeout:30000});
  await page.locator('#profilePage').waitFor({state:'visible'});
  await fn(page);
 }finally{await ctx.close();}
}
const profile=page=>page.locator('#profilePage');
const pick=async(page,pm,ct)=>{
 await page.evaluate(fixture=>{window.name=JSON.stringify(fixture);},{pm,ct});
 await page.reload({waitUntil:'domcontentloaded',timeout:30000});
 await page.locator('#profilePage[data-profile-template="'+pm+'"]').waitFor({state:'visible'});
 await page.waitForFunction(ct=>document.documentElement.dataset.colorThemeId===ct,ct);
 await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:'hidden',timeout:30000});
 await page.locator('[data-profile-generation-value="true"]').filter({hasText:total}).waitFor({state:'visible'});
};
export async function verifyProfileTemplateLayouts(args){
 await fixture(args,async page=>{
  assert.deepEqual(canon.REGISTRY.PM,['PM-01','PM-02','PM-03','PM-04','PM-05','PM-06','PM-07','PM-24']);
  const order=canon.REGISTRY.PM,signatures=new Set();
  for(const [i,pm] of order.entries()){
   const ct=pm==='PM-24'?'CT-02':'CT-03';
   await pick(page,pm,ct);
   for(const width of [320,390]){
    await page.setViewportSize({width,height:844});
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const data=await profile(page).evaluate(node=>{
     const hero=node.querySelector('.source-profile-hero'),avatar=hero.querySelector('.source-profile-avatar'),
       identity=hero.querySelector('.source-profile-name'),gid=hero.querySelector('.standalone-profile-global-id'),
       status=hero.querySelector('.source-profile-third-row'),generation=node.querySelector('[data-profile-generation-value]'),
       tabs=node.querySelector('[data-profile-primary-navigation]');
     const rect=e=>e.getBoundingClientRect();
     const bounds=rect(node),clip=[];
     for(const e of [avatar,identity,gid,status,generation,tabs]){
      const x=rect(e);
      if(x.width<=0||x.height<=0||x.left<bounds.left-1||x.right>bounds.right+1)clip.push(e.className);
     }
     const range=document.createRange();range.selectNodeContents(generation);
     // React can render the D8 number and the unit as two adjacent text
     // nodes. Count distinct visual baselines, not DOM text fragments.
     const fragments=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
     const lineTops=[];
     for(const r of fragments)if(!lineTops.some(top=>Math.abs(top-r.top)<=1))lineTops.push(r.top);
     const valueBounds=rect(generation);
     const textClipped=fragments.some(r=>r.left<valueBounds.left-1||r.right>valueBounds.right+1);
     return {clip,value:generation.textContent.trim(),genre:lineTops.length,textClipped,fragments:fragments.map(r=>({x:r.x,y:r.y,width:r.width,height:r.height})),inside:hero.contains(generation),
       before:rect(generation).bottom<=rect(tabs).top+1,
       generationCount:node.querySelectorAll('[data-profile-generation-value]').length,
       names:node.querySelectorAll('.source-profile-name').length,
       gid:gid.textContent,status:status.children.length,tabs:tabs.children.length,
       signature:[getComputedStyle(hero).gridTemplateColumns,getComputedStyle(avatar).gridColumn,
         getComputedStyle(hero.querySelector('.source-profile-identity')).display,
         getComputedStyle(status).borderTopWidth,getComputedStyle(status.firstElementChild).borderTopColor,
         hero.contains(generation),rect(generation).bottom<=rect(tabs).top+1,
         getComputedStyle(hero).borderRadius].join('|')};
    });
    assert.deepEqual(data.clip,[],pm+'/'+width+' no controls outside Profile frame');
    assert.equal(data.value,total+' kWh',pm+' exact D8 generation');
    assert.equal(data.genre,1,pm+'/'+width+' number and unit stay together '+JSON.stringify(data.fragments));
    assert.equal(data.textClipped,false,pm+'/'+width+' no clipped D8 text '+JSON.stringify(data.fragments));
    assert.equal(data.generationCount,1);assert.equal(data.names,1);
    assert.ok(data.gid.includes(owner));assert.equal(data.status,3);assert.equal(data.tabs,4);
    assert.equal(data.inside,['PM-04','PM-05','PM-06'].includes(pm));
    if(pm==='PM-07')assert.ok(data.before);
    if(width===390)signatures.add(data.signature);
   }
   console.log('PROFILE_TEMPLATE_RENDERED '+(i+1)+' '+pm+' widths=320,390');
  }
  assert.equal(signatures.size,8,'each template has its own geometry');
 });
}
export async function verifyProfileTemplateActions(args){
 await fixture(args,async page=>{
  await pick(page,'PM-01','CT-03');
  const gear=page.locator('.efhc-interface-customization-button');
  await gear.click();
  const surface=profile(page);
  await surface.press('ArrowRight');
  await page.locator('#profilePage[data-profile-template="PM-02"]').waitFor({state:'visible'});
  await gear.click();
  await page.evaluate(()=>{window.name='';});
  await page.reload({waitUntil:'domcontentloaded',timeout:30000});
  await page.locator('#profilePage[data-profile-template="PM-02"]').waitFor({state:'visible'});
  const username=page.locator('[data-profile-username-edit-trigger="true"]');
  await username.waitFor({state:'visible'});
  await username.click();
  const editor=page.locator('[data-profile-username-inline="true"]');
  await editor.locator('#efhc-profile-first-name').waitFor({state:'visible'});
  await editor.locator('#efhc-profile-last-name').waitFor({state:'visible'});
  await editor.locator('#efhc-profile-first-name').fill('Local edit preview');
  // Outside tap cancels; no production or synthetic write is submitted.
  await page.locator('[data-profile-global-id]').first().click();
  await username.waitFor({state:'visible'});
  await page.locator('[data-profile-avatar-entry="settings"]').click();
  const avatar=page.locator('.efhc-profile-avatar-editor');
  await avatar.waitFor({state:'visible'});
  await page.locator('.efhc-modal-sheet:has(.efhc-profile-avatar-editor) .efhc-modal-close').click();
  await avatar.waitFor({state:'hidden'});
  await page.locator('[data-profile-settings-entry="interface-card"]').click();
  const settings=page.locator('[data-modal-surface="profile-settings"]');
  await settings.waitFor({state:'visible'});
  await settings.locator('.efhc-modal-close').click();
  await settings.waitFor({state:'hidden'});
  for(const tab of ['wallet','history','profile']){
    await page.locator('[data-profile-tab="'+tab+'"]').click();
    await page.locator('[data-profile-content="'+tab+'"]').waitFor({state:'visible'});
    assert.equal(await profile(page).getAttribute('data-profile-template'),'PM-02');
  }
  await page.locator('[data-profile-tab="faq"]').click();
  await page.locator('.efhc-faq-shell').waitFor({state:'visible'});
  await page.goBack({waitUntil:'domcontentloaded'});
  await page.locator('#profilePage[data-profile-template="PM-02"]').waitFor({state:'visible'});
  await page.locator('[data-provider-entry="profile-footer"]').click();
  await page.locator('[data-profile-content="providers"]').waitFor({state:'visible'});
  assert.equal(await profile(page).getAttribute('data-profile-template'),'PM-02');
  console.log('PROFILE_TEMPLATE_ACTIONS_PASS saved PM-02, username cancel, avatar, settings, navigation');
 });
}
