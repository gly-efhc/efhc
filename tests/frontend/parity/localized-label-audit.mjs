import assert from "node:assert/strict";
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";

const languages=["ru","en","uk","de","fr","es","it","tr","pl","da","hi","id","sw","pt","ko","ja","vi","ms","th","fil","nl"];
const routes=["","ads/","browser-shop/","browser-shop/orders/","browser-shop/profile/","exchange/","faq/","hub/","panels/","panels/portfolio/","ranks/","referrals/","referrals/active/","referrals/inactive/","referrals/my/","support/","tasks/","web-profile/","withdraw/"];
const normalize=value=>String(value).replace(/\s+/gu," ").trim();

async function measure({known,viewport,progressPrefix}) {
  await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
  for(const el of document.querySelectorAll('[data-interface-app-mode="user"] :is(.efhc-energy-chip > span, [data-metric-fit])')){
    const box=el.getBoundingClientRect();
    if(!box.width || !box.height)continue;
    const range=document.createRange();
    range.selectNodeContents(el);
    if(getComputedStyle(el).whiteSpace!=="nowrap" || range.getBoundingClientRect().width>box.width+1){
      throw Error("Metric caption does not fit on one line at "+viewport+"px: "+el.textContent);
    }
  }
  const results=[];
  const keyFor=label=>known[label] || (
    progressPrefix && label.startsWith(progressPrefix + ": Lvl ") ? "referrals.to_next" : null
  );
  const paintable=el=>{
    const b=el.getBoundingClientRect();
    return b.width>0 && b.height>0 && getComputedStyle(el).visibility==="visible";
  };
  const nodes=document.createTreeWalker(document.querySelector("#__next")||document.body,NodeFilter.SHOW_TEXT);
  for(let node=nodes.nextNode();node;node=nodes.nextNode()){
    const label=node.textContent.replace(/\s+/gu," ").trim();
    if(!label)continue;
    const element=node.parentElement;
    const option=element?.closest("[data-locale][role=option]");
    const key=keyFor(label) || (option && label.length>2 && !/\p{Regional_Indicator}/u.test(label) ? "picker."+option.dataset.locale : null);
    if(!key||!element||element.closest("[aria-hidden=true],script,style,[hidden],.sr-only,.efhc-withdraw-request-filters")||!paintable(element))continue;
    const range=document.createRange();
    range.selectNodeContents(node);
    const boxes=[...range.getClientRects()].filter(b=>b.width>1&&b.height>1);
    if(!boxes.length)continue;
    const left=Math.min(...boxes.map(b=>b.left)),right=Math.max(...boxes.map(b=>b.right));
    const host=element.closest("button,a,[role=button],[role=tab],[role=option],h1,h2,h3,h4,label");
    let max=0, container=null;
    for(let e=element;e&&e!==document.body;e=e.parentElement){
      const css=getComputedStyle(e);
      if(e.clientWidth===0||!["hidden","clip","auto","scroll"].includes(css.overflowX))continue;
      const b=e.getBoundingClientRect();
      if(b.right<=0||b.left>=viewport)break;
      const clipLeft=b.left+e.clientLeft,clipRight=clipLeft+e.clientWidth;
      const outside=Math.max(clipLeft-left,right-clipRight);
      if(outside>max){
        max=outside;container={clipped:Math.round(outside),usable:e.clientWidth,
          ellipsis:css.textOverflow==="ellipsis",tag:e.tagName,classes:String(e.className).slice(0,150)};
      }
    }
    if(host&&paintable(host)){
      const b=host.getBoundingClientRect(), outside=Math.max(b.left-left,right-b.right);
      if(outside>max){
        max=outside;container={clipped:Math.round(outside),usable:Math.round(b.width),ellipsis:false,tag:host.tagName,classes:String(host.className).slice(0,150)};
      }
    }
    if(max>2&&container)results.push({key,label,...container});
  }
  return results;
}

export async function runLocalizedLabelAudit({browser,base,root,artifactDir}) {
  const viewportWidths=[320,390], results=[], errors=[], coverage=[];
  // Optional broad inventory. The mandatory regression touches only the
  // surfaces this change protects, and never a remote browser or account.
  const full=process.env.EFHC_LOCALIZED_LABEL_AUDIT==="1";
  const targetRoutes=full ? routes : ["","browser-shop/","ranks/","referrals/","web-profile/"];
  const localeDictionaries=Object.fromEntries(await Promise.all(languages.map(async l=>
    [l,JSON.parse(await readFile(path.join(root,"locale",l+".json"),"utf8"))])));
  const baseOrigin=new URL(base).origin;
  let offset=0;
  await Promise.all(Array.from({length:4},async()=>{
    for(let idx=offset++;idx<languages.length;idx=offset++){
      const lang=languages[idx], dict=localeDictionaries[lang], known=Object.create(null);
      for(const [key,v] of Object.entries(dict)) {
        const label=normalize(v);
        if(label.length<2||label.length>130||v.includes("{{"))continue;
        known[label]=known[label] ? known[label]+"|"+key : key;
      }
      const isolated=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,serviceWorkers:"block"});
      await isolated.route("**/*",route=>new URL(route.request().url()).origin===baseOrigin ? route.continue():route.abort());
      await isolated.addInitScript(l=>{
        localStorage.setItem("EFHC_DEVICE_VIEW_PREFERENCES",JSON.stringify({
          interface_settings_version:4,lang:l,color_theme_id:"CT-03",global_theme_id:"03",theme_mode:"dark",music_enabled:false
        }));
      },lang);
      try {
        const tab=await isolated.newPage();
        for(const route of targetRoutes){
          try {
            const target=base+route;
            await tab.setViewportSize({width:390,height:844});
            const response=await tab.goto(target,{waitUntil:"domcontentloaded",timeout:15000});
            if(!response?.ok()) throw Error("document HTTP "+response?.status());
            await tab.waitForFunction(l=>document.documentElement.dataset.efhcLocale===l,lang,{timeout:6000});
            await tab.evaluate(async()=>{await document.fonts.ready;await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));});
            for(const width of viewportWidths){
              await tab.setViewportSize({width,height:844});
              const entries=await tab.evaluate(measure,{known,viewport:width,progressPrefix:dict["referrals.to_next"]});
              coverage.push({lang,route,width});
              for(const x of entries)results.push({lang,route,width,...x});
            }
            if(route==="web-profile/"){
              const trigger=tab.locator("#profilePage .source-profile-language-button"), menu=tab.locator("#profilePage .source-profile-language-menu");
              if(await trigger.isVisible()){
                await trigger.click({timeout:3000}); await menu.waitFor({state:"visible",timeout:3000});
                for(const width of viewportWidths){
                  await tab.setViewportSize({width,height:844});
                  const entries=await tab.evaluate(measure,{known,viewport:width,progressPrefix:dict["referrals.to_next"]});
                  coverage.push({lang,route:"picker/",width});
                  for(const x of entries.filter(x=>x.key.startsWith("picker.")))results.push({lang,route:"picker/",width,...x});
                }
              }
            }
          }catch(e){errors.push({lang,route,error:String(e).split("\n")[0].slice(0,180)});}
        }
      }finally{await isolated.close();}
    }
  }));
  const byKey=new Map();
  for(const x of results.sort((a,b)=>b.clipped-a.clipped)){
    const key=x.lang+"/"+x.key;
    if(!byKey.has(key))byKey.set(key,x);
  }
  await writeFile(path.join(artifactDir,"localized-label-audit.json"),JSON.stringify({languages,routes:targetRoutes,viewportWidths,coverage,results,errors},null,2));
  console.log("LOCALIZED_LABEL_AUDIT_SUMMARY",JSON.stringify({coverage:coverage.length,touched:[...new Set(coverage.map(x=>x.lang))],issues:results.length,unique:byKey.size,errors:errors.length,examples:errors.slice(0,14)}));
  for(const row of byKey.values())console.log("LOCALIZED_LABEL_AUDIT_ROW",JSON.stringify(row));
  assert.equal(errors.length,0,"Localization navigation errors");
  assert.equal(coverage.length,languages.length*(targetRoutes.length+1)*viewportWidths.length,
    "Every selected language, route and Profile picker must render at both widths");
  // Russian is the unchanged size reference. At a 320px emulated viewport
  // its legacy short Wallet title still truncates; do not resize that UI.
  const rankLangs=new Set(["vi","pl","ms","th","es","fr","pt","fil","sw"]);
  const walletLangs=new Set(["fr","th","it","de","uk","da","es","pt","id","ms"]);
  const unitLangs=new Set(["tr","da","fil","de"]);
  const remaining=results.filter(({lang,route,key})=>{
    const keys=key.split("|");
    return (route==="picker/"&&key.startsWith("picker.")) ||
       (route==="ranks/"&&rankLangs.has(lang)&&keys.includes("ranks.browser_user_fallback")) ||
       (route===""&&walletLangs.has(lang)&&keys.includes("wallet.title")) ||
       (route===""&&unitLangs.has(lang)&&keys.includes("energy.kwh_suffix_spaced")) ||
       (route===""&&["vi","th","fr"].includes(lang)&&keys.includes("energy.panels_owned")) ||
       (route==="browser-shop/"&&lang==="id"&&keys.includes("profile.lang.id")) ||
       (route==="web-profile/"&&lang==="th"&&keys.includes("profile.page_title"));
  });
  assert.deepEqual(remaining,[],"Previously clipped translation still loses visible text");
}
