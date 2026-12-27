import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {userCacheStorageKey} from './storage-contract.mjs';

const normalize=value=>value.replace(/(?:(?:rgba?)|color)\(([^()]*)\)/gi,(_,inner)=>{
 const alpha=inner.startsWith('srgb')?inner.split('/')[1]:inner.trim().split(/[ ,/]+/)[3];
 return 'ink('+Math.round(Number(alpha?.trim()||1)*255)+')';
}).replace(/,\s*none$/,'');

export async function verifyFoundThemeControls({browser,base,settingsKey}){
 const ctOrder=[3,1,2,4,5,6,7,8,9,10];
 const cases=[['panels/portfolio/','[data-panels-tab-button="archive"]'],['exchange/','[data-exchange-submit-action="true"]'],['panels/','[data-panel-activation-cta]']];
 const canon={};let n=0;
 for(const slot of ctOrder){
  const ct='CT-'+String(slot).padStart(2,'0');
  const context=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:'block'});
  try{
   const origin=new URL(base).origin;
   await context.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
   // Compare one physical variant in all palettes, independent of the OWNER CT02
   // default square preset (covered by its own actual selection/restoration test).
   await context.addInitScript(({ct,key})=>{
    const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:'ru',color_theme_id:ct,music_enabled:false,
      interface_variants:{PT:'PT-01',XH:'XH-01',XC:'XC-01',PA:'PA-05'},
      square_theme_restore:ct==='CT-02'?{PT:'PT-01',RT:'RT-01'}:null});
    for(const k of [key,'EFHC_DEVICE_VIEW_PREFERENCES'])if(!localStorage.getItem(k))localStorage.setItem(k,prefs);
   },{ct,key:settingsKey});
   const page=await context.newPage();
   for(const [route,selector] of cases){
    await page.goto(base+route,{waitUntil:'domcontentloaded',timeout:30000});
    await page.waitForFunction(thisCT=>document.documentElement.dataset.colorThemeId===thisCT,ct);
    await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:'hidden',timeout:30000});
    if(route==='panels/portfolio/')await page.locator('.efhc-panels-tabs[data-pt="PT-01"]').waitFor({state:'visible'});
    if(route==='panels/')await page.locator('.efhc-panels-activation-card[data-pa="PA-11"]').waitFor({state:'visible'});
    const control=page.locator(selector).first();await control.waitFor({state:'visible',timeout:15000});
    await page.addStyleTag({content:selector+'{transition:none!important;animation:none!important}'});
    const data=await control.evaluate((node,route)=>{
     const s=getComputedStyle(node),box=node.getBoundingClientRect();
     const sameCanvas=route==='panels/portfolio/'?getComputedStyle(document.querySelector('#efhc-main-content')).backgroundImage:null;
     return {disabled:node.matches(':disabled'),shape:[s.borderTopWidth,s.borderTopLeftRadius,Math.round(box.height*10)/10,s.fontSize],
      color:[s.backgroundColor,s.backgroundImage,s.borderTopColor,s.boxShadow],sameCanvas};
    },route);
    assert.equal(data.disabled,route!=='panels/portfolio/',route+' retains its default enabled/disabled semantics');
    if(data.sameCanvas)assert.equal(normalize(data.sameCanvas),normalize(data.color[1]),ct+' Portfolio inactive button still matches main canvas');
    const structural={shape:data.shape,material:data.color.map(normalize)};
    if(ct==='CT-03') canon[route]=structural;
    else assert.deepEqual(structural,canon[route],JSON.stringify({ct,route,actual:structural,reference:canon[route]}));
    n++;
   }
  }finally{await context.close();}
 }
 console.log('USER_FOUND_THEME_CONTROLS_PASS ct=10 routes=3 cases='+n);
}

export async function verifyPanelsThemeShape({browser,base,settingsKey}) {
 const origin=new URL(base).origin;
 for(const slot of [3,1,2,4,5,6,7,8,9,10]){
  const ct='CT-'+String(slot).padStart(2,'0');
  const ctx=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:'block'});
  try {
   await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
   await ctx.addInitScript(({ct,key})=>{
    const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:'ru',color_theme_id:ct,interface_variants:{PH:'PH-01',PT:'PT-04'},music_enabled:false});
    for(const name of [key,'EFHC_DEVICE_VIEW_PREFERENCES']){
     if(!localStorage.getItem(name))localStorage.setItem(name,prefs);
    }
   },{ct,key:settingsKey});
   const page=await ctx.newPage();
   for(const route of ['panels/','panels/portfolio/']){
    await page.goto(base+route,{waitUntil:'domcontentloaded',timeout:15000});
    await page.waitForFunction(ct=>document.documentElement.dataset.colorThemeId===ct,ct,{timeout:9000});
    await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:'hidden',timeout:12000});
    if(route==='panels/'){
     const hero=page.locator('[data-panels-hero-source][data-ph="PH-01"]');
     await hero.waitFor({state:'visible'});
     const [shadow,stats]=await hero.evaluate(node=>[getComputedStyle(node).boxShadow,[...node.querySelectorAll('.efhc-game-stat')].map(e=>getComputedStyle(e).boxShadow)]);
     assert.match(shadow,/^rgba\(0, 0, 0, 0\.26\) 0px 14px 34px 0px$/,ct+' PH-01 neutral elevation');
     assert.deepEqual(stats,['none','none','none'],ct+' PH-01 KPI has no second elevation');
    }else{
     const tab=page.locator('#panelsPortfolioPage .efhc-panels-tabs[data-pt="PT-10"] > [data-panels-tab-button="active"][data-active="true"]');
     await tab.waitFor({state:'visible'});
     // Assert the settled shape, not the interpolated box-shadow during startup.
     const transition=await tab.elementHandle();
     try {
      await page.waitForFunction(node=>!node.getAnimations().some(animation=>animation.playState==='running'&&animation.transitionProperty==='box-shadow'),transition,{timeout:3000});
     } finally { await transition.dispose(); }
     const tabs=page.locator('#panelsPortfolioPage .efhc-panels-tabs[data-pt="PT-10"] > [data-panels-tab-button]');
     assert.equal(await tabs.count(),2);
     for(const button of await tabs.all()){
      const shape=await button.evaluate(node=>{
       const s=getComputedStyle(node);
       return {widths:[s.borderTopWidth,s.borderRightWidth,s.borderBottomWidth,s.borderLeftWidth], radii:[s.borderTopLeftRadius,s.borderTopRightRadius,s.borderBottomRightRadius,s.borderBottomLeftRadius],shadow:s.boxShadow,colors:[s.borderTopColor,s.borderRightColor,s.borderBottomColor,s.borderLeftColor]};
      });
      assert.deepEqual(shape.widths,['1px','1px','1px','1px'],ct+' PT-10 complete frame');
      assert.deepEqual(shape.radii,['0px','0px','0px','0px'],ct+' PT-10 square corners');
      assert.equal(shape.shadow,'none',ct+' PT-10 no additional underline');
      assert.ok(shape.colors.every(c=>c===shape.colors[0]&&c!=='rgba(0, 0, 0, 0)'),ct+' PT-10 visible equal edges');
     }
    }
   }
  } finally { await ctx.close(); }
 }
 await verifyAdaptivePanelContents({browser,base,settingsKey});
 console.log('USER_PANELS_THEME_SHAPE_PASS ct=10 ph=PH-01 pt=PT-10');
}


// One OWNER-approved rendered check: every active PH, two widths, with the
// exact mixed snapshot injected only into the isolated local read-only cache.
async function verifyAdaptivePanelContents({browser,base,settingsKey}) {
 const canon=JSON.parse(await fs.readFile(new URL('./source-interface-contract.json',import.meta.url)));
 const owner='0000000042',origin=new URL(base).origin;
 const ctx=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:'allow'});
 try {
  await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
  await ctx.addInitScript(({owner,settingsKey,cacheKey})=>{
   if(!window.name)return;
   const fixture=JSON.parse(window.name);
   const prefs=JSON.stringify({settings_owner:owner,interface_settings_version:4,rank_catalog_revision:2,
    lang:'ru',color_theme_id:fixture.ct,interface_variants:fixture.variants,music_enabled:false});
   sessionStorage.setItem(settingsKey,prefs);
   localStorage.setItem(settingsKey,prefs);
   localStorage.setItem('EFHC_DEVICE_VIEW_PREFERENCES',prefs);
   const count=fixture.vip?112:12;
   const snapshot={
    profile:{global_id:owner,username:'Panel fixture',is_vip:fixture.vip,has_activ:true,main_balance:'100.00000000',
      bonus_balance:'0.00000000',available_kwh:'0.00000000',total_generated_kwh:'0.00000000',
      gen_per_sec_base:'0.00000692',gen_per_sec_vip:'0.00000741'},
    panels:{active_count:count,total_generated_by_panels:'0.00000000',nearest_expire_at:null},
    exchange_preview:{ok:true,available_kwh:'0.00000000',max_exchangeable_kwh:'0.00000000',rate_kwh_to_efhc:'1.00000000',detail:''},
    meta:{server_now_iso:'2026-12-27T00:00:00Z',gen_per_sec_effective:fixture.vip?'0.00082404':'0.00008304',next_scheduler_eta_sec:0,fallback_task_id:null},
    generation_continuation:{as_of_us:'1798329600000000',exchanged_kwh_total:'0.00000000',
      active_panels:Array.from({length:count},(_,i)=>({panel_id:String(i+1),generated_kwh:'0.00000000',remainder:0,
        expires_at_us:'1799329600000000',vip_from_us:fixture.vip&&i<100?'1798329600000000':null}))}
   };
   const stored=JSON.stringify({owner,lastHumanVisitAt:Date.now(),entries:[{key:['syncSnapshot',owner],data:snapshot,updatedAt:Date.now()}]});
   sessionStorage.setItem('efhc:resolved-display-owner',JSON.stringify({global_id:owner,principal:'browser'}));
   sessionStorage.setItem(cacheKey,stored);localStorage.setItem(cacheKey+':'+owner,stored);
  },{owner,settingsKey,cacheKey:userCacheStorageKey});
  const page=await ctx.newPage();
  await page.goto(base+'panels/',{waitUntil:'domcontentloaded'});
  await page.waitForFunction(()=>navigator.serviceWorker?.controller!=null,null,{timeout:30000});
  await ctx.setOffline(true);
  const fixture=async(ph,vip)=>{
   const ct=ph==='PH-24'?'CT-02':'CT-03';
   await page.evaluate(x=>{window.name=JSON.stringify(x)}, {ct,vip,variants:{...canon.DEFAULTS,PH:ph}});
   await page.reload({waitUntil:'domcontentloaded',timeout:30000});
   const physical=canon.SOURCE_STYLE.PH[ph]||ph;
   const hero=page.locator(`[data-panels-hero-source][data-ph="${physical}"][data-panels-generation-mode="${vip?'vip':'base'}"]`);
   await hero.waitFor({state:'visible',timeout:16000});
   return hero;
  };
  for(const ph of canon.REGISTRY.PH){
   const hero=await fixture(ph,true);
   for(const width of [320,390]){
    await page.setViewportSize({width,height:844});
    const output=await hero.evaluate(e=>{
     const values=[...e.querySelectorAll('[data-panel-metric]')];
     const texts=Object.fromEntries(values.map(n=>[n.dataset.panelMetric,n.textContent.replace(/\s+/g,' ').trim()]));
     const clip=[];
     for(const node of values){
      const box=node.closest('.panels-stat,.efhc-game-stat').getBoundingClientRect();
      const walk=document.createTreeWalker(node,NodeFilter.SHOW_TEXT);
      let text;
      while((text=walk.nextNode())){
       if(!text.textContent.trim())continue;
       const range=document.createRange();range.selectNodeContents(text);
       for(const rect of range.getClientRects())if(rect.left<box.left-1||rect.right>box.right+1||rect.top<box.top-1||rect.bottom>box.bottom+1)clip.push(text.textContent);
      }
     }
     return {texts,clip,cells:e.querySelectorAll('.panels-stat,.efhc-game-stat').length};
    });
    assert.equal(output.cells,3,`${ph}/${width} existing metric frames`);
    assert.match(output.texts.active,/112.*BASE.*12.*VIP.*100/);
    assert.match(output.texts['per-panel'],/BASE.*0\.00000692.*VIP.*0\.00000741/);
    assert.match(output.texts.total,/BASE.*0\.00008304.*VIP.*0\.00074100.*0\.00082404/);
    assert.deepEqual(output.clip,[],`${ph}/${width} no metric text crosses frame`);
   }
  }
  const baseHero=await fixture('PH-01',false);
  assert.equal(await baseHero.locator('[data-panel-metric]').count(),0);
  assert.match(await baseHero.innerText(),/0\.00000692 kWh\/s/);
  console.log('PANELS_ADAPTIVE_GENERATION_PASS ph='+canon.REGISTRY.PH.length+' widths=2');
 } finally {await ctx.close();}
}
