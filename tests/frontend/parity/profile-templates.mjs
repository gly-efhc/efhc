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
async function fixture({browser,base,settingsKey,historyMode='page',telegramUsername=null},fn){
 const ctx=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:'block'});
 const origin=new URL(base).origin;
 const nameFixture={saved:name,updates:[]};
 try{
  await ctx.route('**/*',async r=>{
   const req=r.request(),url=new URL(req.url());
   if(url.origin===origin)return r.continue();
   const headers={'Access-Control-Allow-Origin':origin,'Access-Control-Allow-Credentials':'true','Access-Control-Allow-Methods':'GET,POST,PUT,OPTIONS','Access-Control-Allow-Headers':req.headers()['access-control-request-headers']||'Authorization,Content-Type'};
   if(req.method()==='OPTIONS')return r.fulfill({status:204,headers});
   let body,status=200;
   if(url.pathname.endsWith('/auth/session')&&req.method()==='GET')body={global_id:owner,provider:'telegram',roles:[]};
   else if(url.pathname.endsWith('/profile/avatar/username')&&req.method()==='GET')body={global_id:owner,username:nameFixture.saved,first_name:'EFHC',last_name:'Profile',telegram_username:telegramUsername};
   else if(url.pathname.endsWith('/profile/avatar/username')&&req.method()==='PUT'){
    const update=req.postDataJSON();nameFixture.updates.push(update);nameFixture.saved=update.username;
    body={global_id:owner,username:nameFixture.saved};
   }
   else if(url.pathname.endsWith('/sync/me')&&req.method()==='POST')body={...snapshot,profile:{...snapshot.profile,username:nameFixture.saved}};
   else if(url.pathname.endsWith('/wallets/me')&&req.method()==='GET')body={is_connected:false,wallets:[]};
   else if(url.pathname.endsWith('/profile/history')&&req.method()==='GET'&&historyMode==='page')body={items:[],next_cursor:'fixture-next',page_size:50};
   else {status=503;body={};}
   return r.fulfill({status,headers,contentType:'application/json',body:JSON.stringify(body)});
  });
  await ctx.addInitScript(({owner,settingsKey,cacheKey,authKey,snapshot,defaults})=>{
   const requested=window.name ? JSON.parse(window.name) : null;
   const selection=requested?.pm||'PM-01';
   const ct=requested?.ct||'CT-03';
   const prefs=JSON.stringify({settings_owner:owner,interface_settings_version:4,rank_catalog_revision:2,lang:'ru',
      color_theme_id:ct,interface_variants:{...defaults,PM:selection,...(requested?.hi?{HI:requested.hi}:{})},music_enabled:false});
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
  await fn(page,nameFixture);
 }finally{await ctx.close();}
}
const profile=page=>page.locator('#profilePage');
const pick=async(page,pm,ct,hi,expected=pm)=>{
 await page.evaluate(fixture=>{window.name=JSON.stringify(fixture);},{pm,ct,hi});
 await page.reload({waitUntil:'domcontentloaded',timeout:30000});
 await page.locator('#profilePage[data-profile-template="'+expected+'"]').waitFor({state:'visible'});
 await page.waitForFunction(ct=>document.documentElement.dataset.colorThemeId===ct,ct);
 await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:'hidden',timeout:30000});
 await page.locator('[data-profile-generation-value="true"]').filter({hasText:total}).waitFor({state:'visible'});
};
export async function verifyProfileTemplateLayouts(args){
 await fixture(args,async page=>{
  assert.deepEqual(canon.REGISTRY.PM,['PM-01','PM-02','PM-03','PM-08','PM-09','PM-06','PM-07','PM-24']);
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
       avatarLeft:rect(avatar).right<=rect(identity).left+1,
       genBeforeStatus:rect(generation).top<rect(status).top,
       gidWide:rect(gid).left<=rect(avatar).left+1 && rect(gid).right>=rect(identity).right-1,
       generationBackground:getComputedStyle(generation.parentElement).backgroundColor,
       generationImage:getComputedStyle(generation.parentElement).backgroundImage,
       generationShadow:getComputedStyle(generation.parentElement).boxShadow,
       generationBorder:getComputedStyle(generation.parentElement).borderBottomWidth,
       generationCount:node.querySelectorAll('[data-profile-generation-value]').length,
       names:node.querySelectorAll('.source-profile-name').length,
       gid:gid.textContent,status:status.children.length,tabs:tabs.children.length,
       signature:[getComputedStyle(hero).gridTemplateColumns,getComputedStyle(avatar).gridColumn,
         getComputedStyle(hero.querySelector('.source-profile-identity')).display,
         getComputedStyle(status).borderTopWidth,getComputedStyle(status.firstElementChild).borderTopColor,
         hero.contains(generation),rect(generation).bottom<=rect(tabs).top+1,
         getComputedStyle(hero).borderRadius,getComputedStyle(gid).gridColumn,
         getComputedStyle(generation.parentElement).flexDirection,rect(generation).top<rect(status).top].join('|')};
    });
    assert.deepEqual(data.clip,[],pm+'/'+width+' no controls outside Profile frame');
    assert.equal(data.value,total+' kWh',pm+' exact D8 generation');
    assert.equal(data.genre,1,pm+'/'+width+' number and unit stay together '+JSON.stringify(data.fragments));
    assert.equal(data.textClipped,false,pm+'/'+width+' no clipped D8 text '+JSON.stringify(data.fragments));
    assert.equal(data.generationCount,1);assert.equal(data.names,1);
    assert.ok(data.gid.includes(owner));assert.equal(data.status,3);assert.equal(data.tabs,4);
    assert.equal(data.inside,['PM-06','PM-08'].includes(pm));
    if(pm==='PM-07')assert.ok(data.before);
    if(pm==='PM-08'||pm==='PM-09')assert.ok(data.avatarLeft,pm+' avatar must remain on the left');
    if(pm==='PM-08')assert.ok(data.genBeforeStatus,pm+' generation above status strip');
    if(pm==='PM-08'||pm==='PM-06'){
     assert.equal(data.generationBackground,'rgba(0, 0, 0, 0)',pm+' no backing');
     assert.equal(data.generationImage,'none',pm+' no gradient');
     assert.equal(data.generationShadow,'none',pm+' no shadow');
     if(pm==='PM-06')assert.equal(data.generationBorder,'1px',pm+' frame preserved');
    }
    if(pm==='PM-09')assert.ok(data.gidWide,pm+' Global ID occupies the full row');
    if(width===390)signatures.add(data.signature);
   }
   await page.evaluate(()=>{window.name='';});
   await page.reload({waitUntil:'domcontentloaded',timeout:30000});
   await page.locator('#profilePage[data-profile-template="'+pm+'"]').waitFor({state:'visible'});
   console.log('PROFILE_TEMPLATE_RENDERED '+(i+1)+' '+pm+' widths=320,390 saved=true');
  }
  assert.equal(signatures.size,8,'each template has its own geometry');
  for(const retired of ['PM-04','PM-05'])await pick(page,retired,'CT-03',undefined,'PM-01');
  console.log('PROFILE_RETIRED_SELECTION_FALLBACK_PASS PM-04/05 -> PM-01');
  // Same built CSS and Admin hero structure, isolated from account mutations.
  const alignment=await page.evaluate(()=>{
   const shell=document.querySelector('.efhc-independent-shell');
   const prior=shell.dataset.interfaceAppMode;
   shell.dataset.interfaceAppMode='admin';
   const fixture=document.createElement('div');
   fixture.className='efhc-profile-page efhc-admin-user-profile';
   fixture.dataset.adminPageMarker='ADM-01';
   fixture.style.width='100%';
   fixture.innerHTML='<section class="efhc-profile-hero" data-profile-hero-layout="three-line"><div class="efhc-profile-avatar"></div><div class="efhc-profile-identity"><div class="efhc-profile-name-row"><div class="efhc-profile-name">Test Name</div></div><div class="efhc-profile-global-id"><span>Global ID -</span><strong>0000000042</strong></div><div class="efhc-profile-third-row"><span>Lvl</span><span>VIP</span><span>Activ</span></div></div></section>';
   shell.append(fixture);
   const row=fixture.querySelector('.efhc-profile-name-row'),name=fixture.querySelector('.efhc-profile-name'),gid=fixture.querySelector('.efhc-profile-global-id'),identity=fixture.querySelector('.efhc-profile-identity');
   const range=document.createRange();range.selectNodeContents(name);
   const value={rowLeft:row.getBoundingClientRect().left,identityLeft:identity.getBoundingClientRect().left,textLeft:range.getBoundingClientRect().left,gidLeft:gid.getBoundingClientRect().left,rowWidth:row.getBoundingClientRect().width,identityWidth:identity.getBoundingClientRect().width,align:getComputedStyle(name).textAlign};
   fixture.remove();shell.dataset.interfaceAppMode=prior;
   return value;
  });
  assert.equal(alignment.align,'left');
  assert.ok(Math.abs(alignment.rowLeft-alignment.identityLeft)<=1,JSON.stringify(alignment));
  assert.ok(Math.abs(alignment.textLeft-alignment.identityLeft)<=1,JSON.stringify(alignment));
  assert.ok(Math.abs(alignment.rowWidth-alignment.identityWidth)<=1,JSON.stringify(alignment));
  console.log('ADMIN_SELECTED_NAME_LEFT_PASS rendered shared Admin hero geometry');
 });
}
export async function verifyProfileTemplateActions(args){
 await fixture({...args,telegramUsername:'fixture_user'},async (page,nameFixture)=>{
  await pick(page,'PM-01','CT-03');
  for (const width of [390, 900]) {
    await page.setViewportSize({width,height:844});
    await page.locator('.source-profile-language-button').click();
    const menu=page.locator('.source-profile-language-menu');
    await menu.waitFor({state:'visible'});
    const geometry=await menu.evaluate(node=>{
      const r=node.getBoundingClientRect();
      return {x:r.left+r.width/2,y:r.top+r.height/2,w:document.documentElement.clientWidth,h:window.innerHeight,
        left:r.left,right:r.right,top:r.top,bottom:r.bottom,placement:node.dataset.placement};
    });
    assert.equal(geometry.placement,'center');
    assert.ok(Math.abs(geometry.x-geometry.w/2)<=1 && Math.abs(geometry.y-geometry.h/2)<=1,JSON.stringify(geometry));
    assert.ok(geometry.left>=11 && geometry.right<=geometry.w-11 && geometry.top>=11 && geometry.bottom<=geometry.h-11,JSON.stringify(geometry));
    await menu.locator('[aria-selected="true"]').press('Escape');
    await menu.waitFor({state:'hidden'});
  }
  await page.setViewportSize({width:390,height:844});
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
  const nameInput=editor.locator('#efhc-profile-display-name');
  await nameInput.waitFor({state:'visible'});
  await page.waitForFunction(()=>!document.querySelector('#efhc-profile-display-name')?.disabled);
  assert.equal(await editor.locator('input').count(),1);
  assert.equal(await nameInput.inputValue(),name);
  assert.equal(await editor.locator('[data-profile-telegram-username]').count(),0);
  await nameInput.fill('Local edit preview');
  // Outside tap cancels; no production or synthetic write is submitted.
  await page.locator('[data-profile-global-id]').first().click();
  await username.waitFor({state:'visible'});
  assert.equal(nameFixture.updates.length,0);
  await username.click();
  await nameInput.waitFor({state:'visible'});
  await nameInput.fill('Новая Фамилия Имя');
  await editor.locator('button[type="submit"]').click();
  await username.waitFor({state:'visible'});
  assert.deepEqual(nameFixture.updates,[{username:'Новая Фамилия Имя'}]);
  assert.match(await username.innerText(),/Новая Фамилия Имя/);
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
  await page.waitForURL(url=>url.pathname.endsWith('/faq/'));
  await page.locator('.efhc-faq-shell').waitFor({state:'visible'});
  await page.goBack({waitUntil:'domcontentloaded'});
  await page.waitForURL(url=>url.pathname.endsWith('/web-profile/'));
  await page.locator('#profilePage[data-profile-template="PM-02"]').waitFor({state:'visible'});
  await page.locator('[data-provider-entry="profile-footer"]').click();
  await page.waitForURL(url=>url.pathname.endsWith('/web-profile/')&&url.searchParams.get('section')==='providers');
  await page.locator('[data-profile-content="providers"]').waitFor({state:'visible'});
  assert.equal(await profile(page).getAttribute('data-profile-template'),'PM-02');
  const status=page.locator('[data-provider="telegram"]');
  await status.locator('[data-profile-telegram-username="readonly"]').waitFor({state:'visible'});
  assert.match(await status.innerText(),/\s@fixture_user$/);
  assert.equal(await status.locator('input,button,textarea').count(),0);
  console.log('PROFILE_TEMPLATE_ACTIONS_PASS saved PM-02, username cancel, avatar, settings, navigation');
 });
 await fixture(args,async page=>{
  await pick(page,'PM-01','CT-03');
  await page.locator('[data-provider-entry="profile-footer"]').click();
  const status=page.locator('[data-provider="telegram"][data-provider-state="verified"]');
  await status.waitFor({state:'visible'});
  assert.equal(await status.locator('[data-profile-telegram-username]').count(),0);
  assert.doesNotMatch(await status.innerText(),/@/);
 });
 console.log('USER_LINKED_TELEGRAM_HANDLE_PASS present, missing, read-only, editor excluded');
}

async function corners(page,selector,expected,count){
 const query=page.locator(selector);
 await query.first().waitFor({state:'visible'});
 const v=await query.evaluateAll(nodes=>nodes.map(n=>{
  const c=getComputedStyle(n);
  return [c.borderTopLeftRadius,c.borderTopRightRadius,c.borderBottomRightRadius,c.borderBottomLeftRadius];
 }));
 if(count!==undefined)assert.equal(v.length,count,selector);
 assert.ok(v.length>0);
 for(const radii of v){
  if(expected==='square')assert.deepEqual(radii,['0px','0px','0px','0px'],selector);
  else assert.ok(radii.some(r=>parseFloat(r)>0),selector+' ordinary geometry retained');
 }
}
const profileTabs='#profilePage [data-profile-primary-navigation] > button[data-profile-tab]';
const statusBadges='#profilePage .source-profile-third-row > .efhc-profile-status';
const linkedButton='#profilePage .efhc-profile-provider-entry';
const walletButton='#profilePage [data-wallet-provider-action="connect"]';
export async function verifyProfileSquareControls(args){
 await fixture(args,async page=>{
  for(const i of Array.from({length:10},(_,i)=>i+1)){
   const theme='CT-'+String(i).padStart(2,'0');
   await pick(page,'PM-24',theme);
   await corners(page,profileTabs,'square',4);
   await corners(page,statusBadges,'square',3);
   await corners(page,linkedButton,'square',1);
   await corners(page,'#profilePage .source-profile-avatar','round',1);
   await page.locator('[data-profile-tab="wallet"]').click();
   await page.locator('[data-profile-content="wallet"]').waitFor({state:'visible'});
   await corners(page,walletButton,'square',1);
   await corners(page,profileTabs,'square',4);
   await corners(page,statusBadges,'square',3);
   await page.locator('[data-profile-tab="history"]').click();
   await page.locator('[data-profile-content="history"]').waitFor({state:'visible'});
   await corners(page,profileTabs,'square',4);
   const more=page.locator('#profilePage button[data-history-load-more="true"]');
   await more.waitFor({state:'visible'});
   const material=await more.evaluate(button=>{
    const expected=document.createElement("span");
    expected.style.backgroundColor="var(--efhc-user-soft-inset,color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%))";
    expected.style.border="1px solid rgba(var(--efhc-ct-accent-rgb), .31)";
    button.parentElement.append(expected);
    try{
     const applied=getComputedStyle(button),target=getComputedStyle(expected);
     return {actual:applied.backgroundColor,expected:target.backgroundColor,image:applied.backgroundImage,
      rim:[applied.borderTopColor,applied.borderRightColor,applied.borderBottomColor,applied.borderLeftColor],
      width:[applied.borderTopWidth,applied.borderRightWidth,applied.borderBottomWidth,applied.borderLeftWidth],
      style:[applied.borderTopStyle,applied.borderRightStyle,applied.borderBottomStyle,applied.borderLeftStyle],
      expectedRim:target.borderTopColor};
    } finally{expected.remove();}
   });
   assert.equal(material.actual,material.expected,theme+" actual Balance load-more backing");
   assert.equal(material.image,"none",theme+" no extra gradient");
   console.log("BALANCE_LOAD_MORE_FRAME",theme,JSON.stringify(material));
   assert.deepEqual(material.rim,Array(4).fill(material.expectedRim),theme+" all four borders inherit the selected CT");
   assert.deepEqual(material.width,Array(4).fill("1px"),theme+" exact 1px border");
   assert.deepEqual(material.style,Array(4).fill("solid"),theme+" continuous border");
   await page.locator('[data-profile-tab="profile"]').click();
   await page.locator('[data-profile-content="profile"]').waitFor({state:'visible'});
  }
  await pick(page,'PM-01','CT-03');
  await corners(page,profileTabs,'round',4);
  await corners(page,statusBadges,'round',3);
  await corners(page,linkedButton,'round',1);
  await page.locator('[data-profile-tab="wallet"]').click();
  await corners(page,walletButton,'round',1);
  const walletSource=await fs.readFile(new URL('../../../frontend/src/components/profile/ProfileWalletSection.tsx',import.meta.url),'utf8');
  assert.match(walletSource,/data-wallet-provider-action="connect"[\s\S]*?props\.sessionConnected \? t\("portal.browser_shop.change_wallet"\)/);
  console.log('PROFILE_SQUARE_CONTROLS_PASS ten palettes, all primary tabs, statuses, linked accounts, same connect/change wallet button, ordinary round');
 });
}
const balanceRows='#profilePage [data-history-balances] > .efhc-history-balance-row';
const balanceActions='#profilePage .efhc-history-head-actions > :is(button,a)';
const filters='#profilePage button[data-history-filter]';
const loadMore='#profilePage [data-history-load-more]';
export async function verifyBalanceSquareControls(args){
 await fixture(args,async page=>{
  await pick(page,'PM-24','CT-02','HI-24');
  await page.locator('[data-profile-tab="history"]').click();
  await page.locator('[data-profile-content="history"]').waitFor({state:'visible'});
  await page.waitForFunction(()=>document.documentElement.dataset.userSquareHistory==='true');
  await corners(page,balanceRows,'square',3);
  await corners(page,balanceActions,'square',4);
  await corners(page,filters,'square');
  await corners(page,loadMore,'square',1);
  const gear=page.locator('.efhc-interface-customization-button');
  await gear.click();
  await page.locator('[data-interface-variant-group="HI"]').first().press('ArrowRight');
  await page.waitForFunction(()=>document.documentElement.dataset.userSquareHistory==='false');
  await gear.click();
  await corners(page,balanceRows,'round',3);
  await corners(page,balanceActions,'round',4);
  await corners(page,filters,'round');
  await corners(page,loadMore,'round',1);
 });
 await fixture({...args,historyMode:'error'},async page=>{
  await pick(page,'PM-24','CT-02','HI-24');
  await page.locator('[data-profile-tab="history"]').click();
  await page.locator('[data-history-state="read-error"]').waitFor({state:'visible'});
  await corners(page,'#profilePage [data-history-state="read-error"] button','square',1);
 });
 console.log('BALANCE_SQUARE_CONTROLS_PASS three balances, four head actions, filters, load more, retry, preserved manual ordinary HI');
}
