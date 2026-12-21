/** Diagnostic only: actual exported USER routes, all reachable page design groups.
 * Pair selected variants, not a Cartesian product of unrelated families. */
import fs from "node:fs/promises";
import assert from "node:assert/strict";
const definitions=[
 ["energy","",["SC","HB","HS","EG","BN","EI","PB"]],
 ["panels","panels/",["PH","PA","PT"]],
 ["portfolio","panels/portfolio/",["PT","PC"]],
 ["exchange","exchange/",["XH","XS","XC","XA"]],
 ["withdraw","withdraw/",["WD"]],
 ["tasks","tasks/",["TG"]],
 ["referrals","referrals/",["RG","RP"]],
 ["ranks","ranks/",["KG"]],
 ["profile","web-profile/",["WG","PM"]],
 ["profile-history","web-profile/?section=history",["HI"]],
 ["profile-wallet","web-profile/?section=wallet",["WG"]],
 ["faq","faq/",["FQ"]],
 ["hub","hub/",["HU"]],
 ["settings","web-profile/",[],'[data-profile-settings-entry="interface-card"]','[data-modal-reference-layout="settings"]'],
 ["avatar","web-profile/",[],'[data-profile-avatar-entry="settings"]','[data-modal-portal="body"][role="dialog"]'],
 ["deposit","",[],'[data-action="Deposit"]','[data-modal-reference-layout="deposit"]'],
];
const cts=Array.from({length:10},(_,i)=>"CT-"+String(i+1).padStart(2,"0"));
const routeGroups=new Set(["TG","RG"]); // OWNER has now accepted only these two groups' first slot.
const lim=(groups,registry)=>Math.max(1,...groups.map(g=>routeGroups.has(g)?1:registry[g].length));
const hue=(v)=>v.replace(/(rgba?|color|oklab|oklch|lab|lch)\(([^()]*)\)/gi,(_,format,inside)=>{
 const alpha=inside.includes("/")?inside.split("/")[1]:format==="rgba"?inside.trim().split(/[ ,]+/)[3]:undefined;
 return "ink("+Math.round(Number(alpha?.trim()||1)*255)+")";
}).replace(/,\s*none$/,"");
function capture({groups,dialog}){
 const root=dialog?document.querySelector(dialog):document.querySelector('.efhc-independent-shell[data-interface-app-mode="user"]');
 if(!root)return {missing:"surface"};
 const keys={SC:"sc",HB:"hb",HS:"hs",EG:"eg",BN:"bn",EI:"ei",PB:"pb",RP:"pb",PH:"ph",PT:"pt",PC:"pc",PA:"pa",XH:"xh",XS:"xs",XC:"xc",XA:"xa",TG:"tg",RG:"rg",KG:"kg",WG:"wg",HU:"hu",FQ:"fq",PM:"pm",HI:"hi",WD:"wd"};
 const bound=Object.fromEntries(groups.map(g=>{
  const group=root.querySelector('[data-interface-variant-group="'+g+'"]');
  const field=keys[g];
  return [g,group?.getAttribute("data-"+field)??root.querySelector("[data-"+field+"]")?.getAttribute("data-"+field)??null];
 }));
 const visible=e=> {
  if(e.closest('[hidden],[aria-hidden="true"]'))return false;
  const p=e.getBoundingClientRect();return p.width>0&&p.height>0&&getComputedStyle(e).visibility==="visible";
 };
 const selectors=[["hero",".efhc-game-hero"],["card",".efhc-card,.efhc-rank-card,.efhc-panel-tile"],["modal",".efhc-modal-sheet"],["button",'button,[role="tab"],a.efhc-btn-primary,a.efhc-btn-secondary'],["input","input,select,textarea"],["stat",".efhc-game-stat,.efhc-bonus-earnings-strip"],["nav",".efhc-game-nav_item"]];
 return {bound,roles:selectors.flatMap(([role,query])=>[...root.querySelectorAll(query)].filter(visible).slice(0,55).map((e,index)=>{
  const s=getComputedStyle(e),r=e.getBoundingClientRect();
  const marker=["data-action","data-profile-tab","data-panel-activation-cta","data-panels-tab-button","data-withdraw-action","data-history-export","data-referral-action","data-ranks-refresh-action","data-ranks-show-me-action","data-exchange-max-action","data-exchange-submit-action","data-efhc-ordinary-action"].map(key=>e.hasAttribute(key)?key+"="+e.getAttribute(key):null).find(Boolean)||[...e.classList].filter(c=>c.startsWith("efhc-")).slice(0,3).join(".");
  return {key:role+":"+index,marker,disabled:e.matches(':disabled,[aria-disabled="true"]'),active:e.matches('[aria-pressed="true"],[aria-selected="true"],[data-active="true"]'),
   w:Math.round(r.width),h:Math.round(r.height),bg:s.backgroundColor,image:s.backgroundImage,shadow:s.boxShadow,stroke:s.borderTopWidth,radius:s.borderTopLeftRadius,font:s.fontSize,weight:s.fontWeight,overflow:s.overflowX};
 }))};
}
export async function fullUserThemeTemplateAudit({browser,base,settingsKey,artifactDir}){
 const catalog=JSON.parse(await fs.readFile(new URL('./source-interface-contract.json',import.meta.url),'utf8')),origin=new URL(base).origin;
 const settingsSource=await fs.readFile(new URL("../../../frontend/src/lib/settings.ts",import.meta.url),"utf8");
 const deviceKey=settingsSource.match(/const DEVICE_VIEW_KEY\s*=\s*"([^"]+)"/)?.[1];
 assert.ok(deviceKey,"Current device-only runtime preference namespace must be available");
 const plans=definitions.flatMap(([name,route,groups,open,dialog])=>Array.from({length:lim(groups,catalog.REGISTRY)},(_,slot)=>({
  name,slot,route,groups,open,dialog,variants:Object.fromEntries(groups.map(g=>[g,catalog.REGISTRY[g][routeGroups.has(g)?0:slot%catalog.REGISTRY[g].length]]))
 })));
 // Interleave all colors for each layout; first collect every route's default
 // layout and then its additional variants. Retain a comparable report even if
 // the native Pages verification budget cannot cover the entire inventory.
 const ordered=plans.slice().sort((a,b)=>a.slot-b.slot);
 const slotStart=119, slotEnd=126;
 const selected=[...ordered.slice(slotStart,slotEnd),...ordered.slice(0,96).filter(p=>p.name==="portfolio"||p.name==="panels")];
 const jobs=selected.flatMap(plan=>cts.map(ct=>({ct,...plan}))), samples={};let cursor=0;
 const deadline=Date.now()+165000;
 async function worker(){
  while(cursor<jobs.length && Date.now()<deadline){
   const job=jobs[cursor++], key=job.name+":"+job.slot+":"+job.ct;
   const context=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
   try{
    await context.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
    await context.addInitScript(({key,deviceKey,ct,variants})=>{
     const generic=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",color_theme_id:ct,interface_variants:variants,music_enabled:false});
     localStorage.setItem(key,generic);
     localStorage.setItem(deviceKey,generic);
    },{key:settingsKey,deviceKey,ct:job.ct,variants:{...catalog.DEFAULTS,...job.variants}});
    const page=await context.newPage();page.setDefaultTimeout(3800);
    await page.goto(base+job.route,{waitUntil:"domcontentloaded",timeout:7500});
    await page.waitForFunction(ct=>document.documentElement.dataset.colorThemeId===ct&&
      document.querySelector('.efhc-independent-shell[data-interface-app-mode="user"] #efhc-main-content')?.childElementCount,job.ct,{timeout:4800});
    if(job.open){
     await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:"hidden"});
     await page.locator(job.open).first().click();
     await page.locator(job.dialog).first().waitFor({state:"visible"});
    }
    await page.addStyleTag({content:"button,.efhc-game-hero,.efhc-card,.efhc-modal-sheet{transition:none!important;animation:none!important}"});
    samples[key]=await page.evaluate(capture,{groups:job.groups,dialog:job.dialog});
   }catch(error){samples[key]={missing:error.name==="TimeoutError"?"not mounted before timeout":"cannot measure"};}
   finally{await context.close();}
  }
 }
 await Promise.all(Array.from({length:5},worker));
 const divergences=[],unavailable=[],unbound=[],coverage={};let compared=0;
 for(const job of jobs){
  const key=job.name+":"+job.slot+":"+job.ct, first=job.name+":"+job.slot+":CT-03";
  const row=samples[key], ref=samples[first];
  if(!row||!ref){unavailable.push({key,reason:"not sampled within diagnostic budget"});continue;}
  if(row.missing||ref.missing){unavailable.push({key,reason:row.missing??ref.missing});continue;}
  const missingBindings=job.groups.filter(g=>!row.bound[g]||row.bound[g]!==ref.bound[g]);
  if(missingBindings.length)unbound.push({key,missing:missingBindings,observed:row.bound});
  if(JSON.stringify(row.bound)!==JSON.stringify(ref.bound))continue;
  if(job.groups.length&&job.groups.every(g=>!row.bound[g]))continue;
  compared++;coverage[job.name]=(coverage[job.name]||0)+1;
  for(let i=0;i<Math.min(row.roles.length,ref.roles.length);i++){
   const x=row.roles[i],y=ref.roles[i];
   if(x.key!==y.key||x.marker!==y.marker||x.disabled!==y.disabled||x.active!==y.active)continue;
   for(const f of ["w","h","bg","image","shadow","stroke","radius","font","weight","overflow"]){
    if(typeof x[f]==="string"?hue(x[f])!==hue(y[f]):Math.abs(x[f]-y[f])>1)divergences.push({key,role:x.key,marker:x.marker,disabled:x.disabled,field:f,actual:x[f],CT03:y[f]});
   }
  }
 }
 assert.ok(Object.keys(samples).length>0,"Diagnostic must attempt at least one real case");
 await fs.mkdir(artifactDir,{recursive:true});
 await fs.writeFile(artifactDir+'/efhc-full-user-theme-template-audit.json',JSON.stringify({slotStart,slotEnd,extraRoutes:["portfolio","panels"],fullPlans:ordered.length,planned:jobs.length,attempted:Object.keys(samples).length,compared,coverage,unavailable,unbound,divergences},null,2));
 const materialGroups={};
 for(const row of divergences){
   if(!["bg","image","shadow"].includes(row.field)) continue;
   const key=row.key.split(":")[0]+"/"+row.marker+"/"+row.field;
   materialGroups[key]=(materialGroups[key]||0)+1;
 }
 console.log("USER_GLOBAL_THEME_TEMPLATE_BACKINGS "+JSON.stringify(Object.entries(materialGroups).sort((a,b)=>b[1]-a[1]).slice(0,24)));
 console.log("USER_GLOBAL_THEME_TEMPLATE_AUDIT "+JSON.stringify({slotStart,slotEnd,extraRoutes:["portfolio","panels"],fullPlans:ordered.length,planned:jobs.length,attempted:Object.keys(samples).length,compared,coverage,unavailable:unavailable.length,unbound:unbound.length,divergences:divergences.length}));
}
