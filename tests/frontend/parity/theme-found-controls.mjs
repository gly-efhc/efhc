import assert from 'node:assert/strict';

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
