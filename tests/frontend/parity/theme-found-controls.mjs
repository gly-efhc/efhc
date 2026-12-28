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
 console.log('USER_PANELS_THEME_SHAPE_PASS ct=10 ph=PH-01 pt=PT-10');
}


// One OWNER-approved rendered check: every active PH, two widths, with the
// exact mixed snapshot injected only into the isolated local read-only cache.
export async function verifyAdaptivePanelContents({browser,base,settingsKey}) {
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
   const count=fixture.mode==="mixed"?112:fixture.mode==="vip"?100:fixture.mode==="zero"?0:12;
   const vipCount=fixture.mode==="mixed"||fixture.mode==="vip"?100:0;
   const vip=fixture.mode!=="base";
   const total=fixture.mode==="mixed"?"0.00082404":fixture.mode==="vip"?"0.00074100":fixture.mode==="zero"?"0.00000000":"0.00008304";
   const snapshot={
    profile:{global_id:owner,username:'Panel fixture',is_vip:vip,has_activ:true,main_balance:'100.00000000',
      bonus_balance:'0.00000000',available_kwh:'0.00000000',total_generated_kwh:'0.00000000',
      gen_per_sec_base:'0.00000692',gen_per_sec_vip:'0.00000741'},
    panels:{active_count:count,total_generated_by_panels:'0.00000000',nearest_expire_at:null},
    exchange_preview:{ok:true,available_kwh:'0.00000000',max_exchangeable_kwh:'0.00000000',rate_kwh_to_efhc:'1.00000000',detail:''},
    meta:{server_now_iso:'2026-12-27T00:00:00Z',gen_per_sec_effective:total,next_scheduler_eta_sec:0,fallback_task_id:null},
    generation_continuation:{as_of_us:'1798329600000000',exchanged_kwh_total:'0.00000000',
      active_panels:Array.from({length:count},(_,i)=>({panel_id:String(i+1),generated_kwh:'0.00000000',remainder:0,
        expires_at_us:'1799329600000000',vip_from_us:i<vipCount?'1798329600000000':null}))}
   };
   const stored=JSON.stringify({owner,lastHumanVisitAt:Date.now(),entries:[{key:['syncSnapshot',owner],data:snapshot,updatedAt:Date.now()}]});
   sessionStorage.setItem('efhc:resolved-display-owner',JSON.stringify({global_id:owner,principal:'browser'}));
   sessionStorage.setItem(cacheKey,stored);localStorage.setItem(cacheKey+':'+owner,stored);
  },{owner,settingsKey,cacheKey:userCacheStorageKey});
  const page=await ctx.newPage();
  await page.goto(base+'panels/',{waitUntil:'domcontentloaded'});
  await page.waitForFunction(()=>navigator.serviceWorker?.controller!=null,null,{timeout:30000});
  await ctx.setOffline(true);
  const fixture=async(ph,mode)=>{
   const ct=ph==='PH-24'?'CT-02':'CT-03';
   await page.evaluate(x=>{window.name=JSON.stringify(x)}, {ct,mode,variants:{...canon.DEFAULTS,PH:ph}});
   await page.reload({waitUntil:'domcontentloaded',timeout:30000});
   const physical=canon.SOURCE_STYLE.PH[ph]||ph;
   const hero=page.locator(`[data-panels-hero-source][data-ph="${physical}"][data-panels-generation-mode="${mode==='mixed'?'mixed':'single'}"]`);
   await hero.waitFor({state:'visible',timeout:16000});
   return hero;
  };
  const typographyFailures=[];
  for(const ph of canon.REGISTRY.PH){
   const hero=await fixture(ph,"mixed");
   for(const width of [320,360,390]){
    await page.setViewportSize({width,height:844});
    // Wait for layout and font rendering of the actual compiled app.
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const output=await hero.evaluate(e=>{
     const values=[...e.querySelectorAll('[data-panel-metric]')];
     const rows=Object.fromEntries(values.map(n=>[n.dataset.panelMetric,n.closest('.panels-stat,.efhc-game-stat').textContent.replace(/\s+/g,' ').trim()]));
     const clip=[], wrapped=[], sizeErrors=[], fontSizes=[];
     for(const node of values){
      const cell=node.closest('.panels-stat,.efhc-game-stat');
      const box=cell.getBoundingClientRect();
      const rateRange=document.createRange();rateRange.selectNodeContents(node);
      const rateRects=[...rateRange.getClientRects()];
      if(rateRects.length!==1)wrapped.push(node.dataset.panelMetric);
      // Bound both ends of the visual scale, and verify all three values
      // rather than excusing a tiny number because its column is too narrow.
      const px=parseFloat(getComputedStyle(node).fontSize);
      fontSizes.push(px);
      if(px<11.99 || px>13.01)sizeErrors.push({metric:node.dataset.panelMetric,width:node.clientWidth,px});
      const walk=document.createTreeWalker(cell,NodeFilter.SHOW_TEXT);
      let text;
      while((text=walk.nextNode())){
       if(!text.textContent.trim())continue;
       const range=document.createRange();range.selectNodeContents(text);
       for(const rect of range.getClientRects())if(rect.left<box.left-1||rect.right>box.right+1||rect.top<box.top-1||rect.bottom>box.bottom+1)clip.push(text.textContent);
      }
     }
     const positions=Object.fromEntries(values.map(n=>{const box=n.closest('.panels-stat,.efhc-game-stat').getBoundingClientRect();return [n.dataset.panelMetric,{left:box.left,top:box.top,right:box.right,bottom:box.bottom}]}));
     return {rows,positions,order:values.map(n=>n.dataset.panelMetric),clip,wrapped,sizeErrors,fontSizes,cells:e.querySelectorAll('.panels-stat,.efhc-game-stat').length};
    });
    const artifactDir=process.env.EFHC_PARITY_ARTIFACTS;
    const typographyFailed=output.clip.length||output.wrapped.length||output.sizeErrors.length||
      Math.max(...output.fontSizes)-Math.min(...output.fontSizes)>=0.15;
    if(artifactDir&&(width===360||typographyFailed)){
      await fs.mkdir(artifactDir,{recursive:true});
      await hero.screenshot({path:`${artifactDir}/panel-mixed-${ph}-${width}.png`});
    }
    console.log(`PANELS_MIXED_TYPE ${ph}/${width} ${JSON.stringify({sizes:output.fontSizes,order:output.order,clip:output.clip,wrapped:output.wrapped})}`);
    try {
    assert.equal(output.cells,3,`${ph}/${width} existing metric frames`);
    assert.deepEqual(output.order,ph==="PH-06"?["total","base","vip"]:["base","vip","total"],`${ph}/${width} OWNER mixed metric order`);
    if(ph==="PH-06"){
      const {total,vip,base}=output.positions;
      assert.ok(total.right<=vip.left+1&&total.right<=base.left+1&&base.top<vip.top,`${ph}/${width} total left, BASE above VIP on right`);
    }
    assert.match(output.rows.base,/BASE.*12.*0\.00008304 kWh\/s/);
    assert.match(output.rows.vip,/VIP.*100.*0\.00074100 kWh\/s/);
    assert.match(output.rows.total,/Всего.*112.*0\.00082404 kWh\/s/);
    assert.deepEqual(output.clip,[],`${ph}/${width} no metric text crosses frame`);
    assert.deepEqual(output.wrapped,[],`${ph}/${width} number and kWh/s on one line`);
    assert.deepEqual(output.sizeErrors,[],`${ph}/${width} font range 12–13px`);
    assert.ok(Math.max(...output.fontSizes)-Math.min(...output.fontSizes)<0.15,`${ph}/${width} equal tier and total font sizes`);
    } catch(error) {
     typographyFailures.push({ph,width,message:error.message,output});
    }
   }
  }
  assert.deepEqual(typographyFailures,[],"All mixed tariffs fit the actual frames at all three widths");
  // Keep the selected identifier while the actual rates switch.
  for(const [mode,rate] of [["base","0.00000692"],["vip","0.00000741"],["vip-base","0.00000692"],["zero","0.00000741"]]){
   const single=await fixture("PH-06",mode);
   assert.equal(await single.locator('[data-panel-metric]').count(),0);
   assert.ok((await single.innerText()).includes(rate+" kWh/s"),mode+" correct single tariff");
  }
  await fixture("PH-06","mixed");

  console.log('PANELS_ADAPTIVE_GENERATION_PASS ph='+canon.REGISTRY.PH.length+' widths=3');
 } finally {await ctx.close();}
}
