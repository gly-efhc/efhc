import assert from "node:assert/strict";
import {mkdir,writeFile,readFile} from "node:fs/promises";
const routes=["","panels/","panels/portfolio/","exchange/","withdraw/","tasks/","referrals/","ranks/","web-profile/","hub/"];
const colors=Array.from({length:10},(_,i)=>"CT-"+String(i+1).padStart(2,"0"));
const known=["110,168,255","115,174,252","167,139,250","34,158,217","229,191,88","217,70,239","127,180,255","143,134,255","88,199,180","197,161,90"];
const compact=(color)=>color.replace(/\s+/g,"");
const dropHue=value=>value.replace(/(?:rgba?|color)\(([^()]*)\)/gi,(raw,inner)=>{
  if(inner.startsWith("srgb")) return "ink("+((inner.split("/")[1]||"1").trim())+")";
  const a=inner.trim().split(/[ ,/]+/);
  return "ink("+(a[3]??"1")+")";
});
function snapshot(){
  const shell=document.querySelector('.efhc-independent-shell[data-interface-app-mode="user"]');
  if(!shell)throw Error("USER shell missing");
  const groups=["hs","eg","pa","pt","ph","xh","wd","tg","rg","kg"].map(x=>x.replace(/[^a-z]/g,""));
  const layouts=Object.fromEntries(groups.map(key=>[key,shell.querySelector("[data-"+key+"]")?.getAttribute("data-"+key)||null]));
  const buttons=[...document.querySelectorAll('button,[role="button"],[role="tab"],a.efhc-btn-primary,a.efhc-btn-secondary')].filter(el=>{
    if(!el.closest('.efhc-independent-shell[data-interface-app-mode="user"],[data-modal-reference-layout="settings"]'))return false;
    const box=el.getBoundingClientRect(),s=getComputedStyle(el);
    return box.width>0&&box.height>0&&s.visibility==="visible"&&!el.closest("[aria-hidden=true],[hidden]");
  });
  return {layouts,rows:buttons.map((el,i)=>{
    const s=getComputedStyle(el),r=el.getBoundingClientRect();
    const marker=["data-action","data-profile-tab","data-panel-activation-cta","data-panels-tab-button","data-withdraw-action","data-history-export","data-referral-action","data-ranks-refresh-action","data-ranks-show-me-action","data-exchange-max-action","data-exchange-submit-action","data-efhc-ordinary-action","data-pwa-clear-public-cache","data-referral-share-kind"].map(key=>{
      const v=el.getAttribute(key);
      return v===null?null:key+"="+v;
    }).find(Boolean)||"class:"+[...el.classList].filter(n=>/^efhc-/.test(n)).slice(0,3).join(".");
    return {i,marker,disabled:el.matches(":disabled,[aria-disabled=true]"),selected:el.matches("[aria-selected=true],[aria-pressed=true],[data-active=true]"),
      height:Math.round(r.height*10)/10,width:Math.round(r.width*10)/10,border:s.borderTopWidth,radius:s.borderTopLeftRadius,
      background:s.backgroundColor,image:s.backgroundImage,shadow:s.boxShadow,font:s.fontSize,weight:s.fontWeight,
      edge:s.borderTopColor,fg:s.color};
  })};
}
export async function auditUserThemeChromaOnly({browser,base,settingsKey,artifactDir}){
  const reference=JSON.parse(await readFile(new URL("./source-interface-contract.json",import.meta.url),"utf8"));
  const origin=new URL(base).origin, samples={};
  for(const ct of colors){
    const context=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    try {
      await context.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
      await context.addInitScript(({key,ct,designs})=>{if(!localStorage.getItem(key))localStorage.setItem(key,JSON.stringify({interface_settings_version:4,lang:"ru",color_theme_id:ct,interface_variants:designs,music_enabled:false}));},{key:settingsKey,ct,designs:reference.DEFAULTS});
      const page=await context.newPage();samples[ct]={};
      for(const route of routes){
        await page.goto(base+route,{waitUntil:"domcontentloaded",timeout:30000});
        await page.waitForFunction(id=>document.documentElement.dataset.colorThemeId===id,ct);
        await page.locator("#efhc-main-content").waitFor({state:"attached",timeout:15000});
        await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:"hidden",timeout:30000});
        await page.addStyleTag({content:"button,[role=button],[role=tab]{transition:none!important;animation:none!important}"});
        samples[ct][route||"energy/"]=await page.evaluate(snapshot);
        if(route==="web-profile/"){
          await page.locator('[data-profile-settings-entry="interface-card"]').click({timeout:12000});
          await page.locator('[data-modal-reference-layout="settings"]').waitFor({state:"visible",timeout:12000});
          samples[ct]["web-profile/settings"] = await page.evaluate(snapshot);
        }
      }
    } finally { await context.close(); }
  }
  const ref=samples["CT-03"], findings=[],coverage=[];
  const keys=["height","width","border","radius","background","image","shadow","font","weight"];
  for(const ct of colors) for(const [route,view] of Object.entries(samples[ct])){
    const baseline=ref[route];const sameLayouts=JSON.stringify(view.layouts)===JSON.stringify(baseline.layouts);
    coverage.push({ct,route,matchedLayout:sameLayouts,buttons:view.rows.length});
    if(!sameLayouts)continue;
    const n=Math.min(view.rows.length,baseline.rows.length);
    for(let i=0;i<n;i++){
      const a=view.rows[i],b=baseline.rows[i];
      if(a.marker!==b.marker||a.disabled!==b.disabled||a.selected!==b.selected)continue;
      const changed=keys.filter(k=>typeof a[k]==="string"?dropHue(a[k])!==dropHue(b[k]):a[k]!==b[k]);
      const fixedEdge=known.findIndex(rgb=>compact(a.edge).includes("("+rgb));
      if(ct!=="CT-03"&&fixedEdge>=0&&fixedEdge!==colors.indexOf(ct)&&!a.disabled)changed.push("foreignAccent");
      if(changed.length)findings.push({ct,route,marker:a.marker,index:i,selected:a.selected,disabled:a.disabled,changed});
    }
  }
  assert.equal(coverage.length,110,"Expected ten colors across ten routes and Settings");
  await mkdir(artifactDir,{recursive:true});
  await writeFile(artifactDir+"/efhc-user-chroma-only-audit.json",JSON.stringify({coverage,findings,samples},null,2));
  console.log("USER_CHROMA_ONLY_AUDIT "+JSON.stringify({cases:coverage.length,matchedLayouts:coverage.filter(r=>r.matchedLayout).length,findings:findings.length,ct10:findings.filter(x=>x.ct==="CT-10").slice(0,60)}));
}
