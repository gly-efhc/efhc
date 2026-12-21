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
   await context.addInitScript(({ct,key})=>{if(!localStorage.getItem(key))localStorage.setItem(key,JSON.stringify({interface_settings_version:4,lang:'ru',color_theme_id:ct,music_enabled:false}));},{ct,key:settingsKey});
   const page=await context.newPage();
   for(const [route,selector] of cases){
    await page.goto(base+route,{waitUntil:'domcontentloaded',timeout:30000});
    await page.waitForFunction(thisCT=>document.documentElement.dataset.colorThemeId===thisCT,ct);
    await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:'hidden',timeout:30000});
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
