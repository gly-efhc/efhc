const {chromium}=require(process.env.EFHC_BROWSER_MODULE);
(async()=>{
let b=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN,args:["--no-sandbox"]});
const base="http://127.0.0.1:8765/efhc/";
for(const [variant,ct,balance] of [["WD-01","CT-03","20.00000000"],["WD-24","CT-02","20.00000000"],["WD-25","CT-03","20.00000000"],["WD-01","CT-03","2.00000000"],["WD-01","CT-03","0.00000000"]]){
 let c=await b.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
 try{
 await c.route("**/*",r=>new URL(r.request().url()).origin===new URL(base).origin?r.continue():r.abort());
 await c.addInitScript(({variant,ct,balance})=>{
 const owner="0000000042",cacheKey="EFHC_USER_DATA_CACHE_V1";
 const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,color_theme_id:ct,lang:"ru",settings_owner:owner,music_enabled:false,interface_variants:{WD:variant},square_theme_restore:ct==="CT-02"?{}:null});
 localStorage.setItem("EFHC_USER_SETTINGS_V1",prefs);localStorage.setItem("EFHC_USER_SETTINGS_V1:"+owner,prefs);sessionStorage.setItem("EFHC_USER_SETTINGS_V1",prefs);localStorage.setItem("EFHC_DEVICE_VIEW_PREFERENCES",prefs);
 const snapshot={profile:{global_id:owner,username:"Offline Owner",is_vip:false,has_activ:false,main_balance:balance,bonus_balance:"0.00000000",available_kwh:"0.00000000",total_generated_kwh:"0.00000000",gen_per_sec_base:"0.00000692",gen_per_sec_vip:"0.00000741"},panels:{active_count:0,total_generated_by_panels:"0.00000000",nearest_expire_at:null},exchange_preview:{ok:true,available_kwh:"0.00000000",max_exchangeable_kwh:"0.00000000",rate_kwh_to_efhc:"1.00000000",detail:""},meta:{server_now_iso:new Date().toISOString(),gen_per_sec_effective:"0.00000000",next_scheduler_eta_sec:0,fallback_task_id:null}};
 const stored={owner,lastHumanVisitAt:Date.now(),entries:[{key:["syncSnapshot",owner],data:snapshot,updatedAt:Date.now()-2000}]};
 sessionStorage.setItem("efhc:resolved-display-owner",JSON.stringify({global_id:owner,principal:"browser"}));
 sessionStorage.setItem(cacheKey,JSON.stringify(stored));localStorage.setItem(cacheKey+":"+owner,JSON.stringify(stored));
 Object.defineProperty(navigator,"onLine",{configurable:true,get:()=>false});
 },{variant,ct,balance});
 const p=await c.newPage();p.on("pageerror",e=>console.log("PAGEERROR",e.message));
 await p.goto(base+"withdraw/",{waitUntil:"domcontentloaded",timeout:15000});
 await p.locator("[data-withdraw-amount-input]").waitFor({state:"visible",timeout:20000});
 await p.waitForFunction(({variant,ct})=>document.documentElement.dataset.colorThemeId===ct && document.querySelector(".efhc-withdraw-shell")?.dataset.wd===(variant==="WD-25"?"WD-21":"WD-01") && ((variant==="WD-24")=== (document.documentElement.dataset.userSquarePage==="true")),{variant,ct},{timeout:12000});
 const read=()=>p.locator(".efhc-withdraw-create-card").evaluate(n=>{let q=s=>n.querySelector(s),i=q("[data-withdraw-amount-input]"),h=q("#efhc-withdraw-amount-helper"),w=q('[data-withdraw-action="connect-wallet"]'),s=q('[data-withdraw-action="create"]'),r=e=>e?.getBoundingClientRect(),st=getComputedStyle(h),is=getComputedStyle(i);return {value:i.value,invalid:i.getAttribute("aria-invalid"),color:is.color,border:is.borderTopColor,feedback:h.textContent,helperBorder:st.borderTopWidth,helperBg:st.backgroundColor,helperRole:h.getAttribute("role"),gap:Math.round(r(h).top-r(i).bottom),nextGap:Math.round((r(w)||r(s)).top-r(h).bottom),height:Math.round(r(n).height),createDisabled:s.disabled,actualBalance:document.querySelector("[data-header-balance-value]")?.dataset.headerBalanceValue,physical:document.querySelector(".efhc-withdraw-shell")?.dataset.wd,theme:document.documentElement.dataset.colorThemeId,square:document.documentElement.dataset.userSquarePage};});
 await p.waitForFunction(expected=>document.querySelector("[data-header-balance-value]")?.dataset.headerBalanceValue===expected,balance,{timeout:12000});
 for (const width of [320,390]){await p.setViewportSize({width,height:844});let i=p.locator("[data-withdraw-amount-input]");for(const val of ["","0","9.99","10","10.","-1","1e2","12,5","10.123456789","20","20.00000001"]){await i.fill(val);await i.blur();console.log(JSON.stringify({variant,ct,balance,width,case:val,...await read()}));}
 await p.locator(".efhc-withdraw-max-cta").click();console.log(JSON.stringify({variant,ct,balance,width,case:"MAX",...await read()}));}
 }catch(e){console.log("AUDIT_ERROR",variant,balance,e.message);process.exitCode=1}finally{await c.close()}
}
await b.close();
})().catch(e=>{console.error(e);process.exitCode=1})
