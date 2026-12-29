import assert from "node:assert/strict";

export async function verifyWithdrawFeedback({browser,base,settingsKey,ownerCacheKey}){
 const origin=new URL(base).origin;
 for(const [variant,ct,balance,appearanceOnly] of [["WD-01","CT-03","20.00000000"],["WD-24","CT-02","20.00000000"],["WD-25","CT-03","20.00000000"],["WD-01","CT-03","2.00000000"],["WD-01","CT-03","0.00000000"],...["CT-01","CT-04","CT-05","CT-06","CT-07","CT-08","CT-09","CT-10"].map(ct=>["WD-01",ct,"20.00000000",true])]){
  const c=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
  try{
   await c.route("**/*",r=>new URL(r.request().url()).origin===origin&&["GET","HEAD"].includes(r.request().method())?r.continue():r.abort());
   await c.addInitScript(({variant,ct,balance,settingsKey,ownerCacheKey})=>{
    const owner="0000000042";
    const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,color_theme_id:ct,lang:"ru",settings_owner:owner,music_enabled:false,interface_variants:{WD:variant},square_theme_restore:ct==="CT-02"?{}:null});
    for(const key of [settingsKey,settingsKey+":"+owner,"EFHC_DEVICE_VIEW_PREFERENCES"])localStorage.setItem(key,prefs);
    sessionStorage.setItem(settingsKey,prefs);
    const snapshot={profile:{global_id:owner,username:"Offline Owner",is_vip:false,has_activ:false,main_balance:balance,bonus_balance:"0.00000000",available_kwh:"0.00000000",total_generated_kwh:"0.00000000",gen_per_sec_base:"0.00000692",gen_per_sec_vip:"0.00000741"},panels:{active_count:0,total_generated_by_panels:"0.00000000",nearest_expire_at:null},exchange_preview:{ok:true,available_kwh:"0.00000000",max_exchangeable_kwh:"0.00000000",rate_kwh_to_efhc:"1.00000000",detail:""},meta:{server_now_iso:new Date().toISOString(),gen_per_sec_effective:"0.00000000",next_scheduler_eta_sec:0,fallback_task_id:null}};
    const stored={owner,lastHumanVisitAt:Date.now(),entries:[{key:["syncSnapshot",owner],data:snapshot,updatedAt:Date.now()-2000}]};
    sessionStorage.setItem("efhc:resolved-display-owner",JSON.stringify({global_id:owner,principal:"browser"}));
    sessionStorage.setItem(ownerCacheKey,JSON.stringify(stored));localStorage.setItem(ownerCacheKey+":"+owner,JSON.stringify(stored));
    Object.defineProperty(navigator,"onLine",{configurable:true,get:()=>false});
   },{variant,ct,balance,settingsKey,ownerCacheKey});
   const page=await c.newPage();
   await page.goto(base+"withdraw/",{waitUntil:"domcontentloaded",timeout:25000});
   const input=page.locator("[data-withdraw-amount-input]");
   await input.waitFor({state:"visible"});
   await page.waitForFunction(({variant,ct,balance})=>document.documentElement.dataset.colorThemeId===ct && document.querySelector(".efhc-withdraw-shell")?.dataset.wd===(variant==="WD-25"?"WD-21":"WD-01") && ((variant==="WD-24")===(document.documentElement.dataset.userSquarePage==="true"))&&document.querySelector("[data-header-balance-value]")?.dataset.headerBalanceValue===balance,{variant,ct,balance});
   const material=()=>input.evaluate(el=>{
    const scope=el.closest(".efhc-withdraw-shell"),button=scope.querySelector('[data-withdraw-action="create"]'),csv=scope.querySelector('[data-history-export="csv-server-side"]');
    const style=getComputedStyle(el),rect=el.getBoundingClientRect();
    return {radius:style.borderRadius,buttonRadius:getComputedStyle(button).borderRadius,csvRadius:getComputedStyle(csv).borderRadius,outline:style.outlineStyle,shadow:style.boxShadow,background:style.backgroundColor,border:style.borderTopColor,width:rect.width,height:rect.height};
   });
   const normal=await material();
   assert.equal(normal.radius,normal.csvRadius,ct+" amount radius");
   assert.equal(normal.buttonRadius,normal.csvRadius,ct+" create radius");
   await input.focus();
   await input.fill("10");
   const editing=await material();
   assert.equal(editing.outline,"none",ct+" no extra outline");
   assert.equal(editing.shadow,"none",ct+" no focus glow");
   assert.deepEqual(editing,normal,ct+" input material and geometry unchanged");
   await input.blur();
   if(appearanceOnly)continue;
   for(const width of [320,390]){
    await page.setViewportSize({width,height:844});
    const read=()=>page.locator(".efhc-withdraw-create-card").evaluate(el=>{
     const input=el.querySelector("[data-withdraw-amount-input]"),helper=el.querySelector("#efhc-withdraw-amount-helper"),slot=helper.parentElement,wallet=el.querySelector('[data-withdraw-action="connect-wallet"]'),button=el.querySelector('[data-withdraw-action="create"]');
     const rect=x=>x.getBoundingClientRect(),style=getComputedStyle(helper),ink=getComputedStyle(input);
     return {invalid:input.getAttribute("aria-invalid"),value:input.value,color:ink.color,stroke:ink.borderTopColor,background:ink.backgroundColor,feedback:helper.textContent,role:helper.getAttribute("role"),plain:[style.borderTopWidth,style.backgroundColor,style.backgroundImage],gap:rect(slot).top-rect(input).bottom,next:rect(wallet).top-rect(slot).bottom,fit:rect(helper).bottom<=rect(slot).bottom+1,height:rect(el).height,buttonTop:rect(button).top-rect(el).top,disabled:button.disabled};
    });
    let initial;
    for(const value of ["","0","9.99","10","10.","-1","1e2","12,5","10.123456789","20","20.00000001","MAX"]){
     if(value==="MAX")await page.locator(".efhc-withdraw-max-cta").click();else {await input.fill(value);await input.blur();}
     const r=await read(),n=r.value,format=/^\d+(?:\.\d{1,8})?$/.test(n.trim()),num=Number(n),ok=n===""||format&&num>=10&&num<=Number(balance),bad=!ok;
     assert.equal(r.invalid,String(bad),variant+" "+width+" "+value);
     assert.equal(r.color,bad?"rgb(255, 144, 153)":"rgb(255, 246, 227)");
     assert.equal(r.role,bad?"alert":null);
     assert.deepEqual(r.plain,["0px","rgba(0, 0, 0, 0)","none"]);
     assert.ok(r.gap>=8&&r.next>=8&&r.fit,"Readable feedback spacing");
     assert.ok(r.disabled,"No wallet, no submit");
     assert.equal(r.feedback,!bad||format&&num<10?"Минимальная сумма вывода — 10 EFHCm.":format?"Сумма превышает доступный баланс EFHCm.":"Введите корректную сумму в EFHCm.");
     if(initial){assert.deepEqual([r.height,r.buttonTop,r.stroke,r.background],[initial.height,initial.buttonTop,initial.stroke,initial.background],"Form and amount backing must remain fixed");}else initial=r;
    }
   }
  }finally{await c.close();}
 }
 console.log("WITHDRAW_FEEDBACK_PASS cases=120 appearance_themes=10 no_write=true");
}
