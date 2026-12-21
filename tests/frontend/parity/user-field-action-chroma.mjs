// Read-only diagnostics: no app CSS, login, action submission or account changes.
import assert from "node:assert/strict";
import fs from "node:fs/promises";

const routes=[
 ["exchange/",[["amount","[data-exchange-amount-input]"],["submit","[data-exchange-submit-action]"],["max","[data-efhc-canon-max]"]]],
 ["withdraw/",[["amount","[data-withdraw-amount-input]"],["create",'[data-withdraw-action="create"]'],["connect",'[data-withdraw-action="connect-wallet"]'],["max","[data-efhc-canon-max]"]]],
 ["web-profile/",[["language",".source-profile-language-button"],["back",'[data-app-navigation="back"]'],["settings",'[data-profile-settings-entry="interface-card"]']]],
 ["faq/",[["search",".efhc-faq-search-control input"],["section",".efhc-faq-section-node"]]]
];
const hues=/rgba?\(([^()]+)\)|color\(([^()]+)\)/gi;
const topology=raw=>raw.replace(hues,(_,legacy,modern)=>{
 const alpha=modern?modern.split("/")[1]:legacy.trim().split(/[,\s/]+/)[3];
 return "color(alpha="+Number(alpha?.trim()||1).toFixed(3)+")";
});
async function probe(node) {
 const s=getComputedStyle(node);
 const borders=[s.borderTopWidth,s.borderTopStyle,s.borderTopColor,s.outlineWidth,s.outlineStyle,s.outlineColor];
 const body=node.getBoundingClientRect();
 return {disabled:node.matches(":disabled,[aria-disabled='true']"),bg:s.backgroundColor,img:s.backgroundImage,
  shadow:s.boxShadow,borders,font:s.fontSize,radius:s.borderRadius,opacity:s.opacity,
  height:Math.round(body.height*10)/10,accent:s.getPropertyValue("--efhc-ct-accent").trim()};
}
export async function auditUserFieldActionChroma({browser,base,settingsKey,artifactDir}) {
 const result=[],missing=[];
 const origin=new URL(base).origin;
 for(const n of [3,1,2,4,5,6,7,8,9,10]){
  const ct="CT-"+String(n).padStart(2,"0");
  const context=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
  try{
   await context.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
   await context.addInitScript(({ct,key})=>{
    const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",color_theme_id:ct,music_enabled:false});
    for(const name of [key,"EFHC_DEVICE_VIEW_PREFERENCES"]){
     if(!localStorage.getItem(name))localStorage.setItem(name,prefs);
     if(!sessionStorage.getItem(name))sessionStorage.setItem(name,prefs);
    }
   },{ct,key:settingsKey});
   const page=await context.newPage();
   for(const [route,roles] of routes){
    try{
     await page.goto(base+route,{waitUntil:"domcontentloaded",timeout:10500});
     await page.waitForFunction(ct=>document.documentElement.dataset.colorThemeId===ct,ct,{timeout:6500});
     for(const [role,selector] of roles){
      const element=page.locator(selector).first();
      if(!await element.isVisible()){missing.push({ct,route,role,reason:"not rendered for this guest and state"});continue}
      result.push({ct,route,role,state:"idle",...await element.evaluate(probe)});
      if(role==="amount"||role==="search"){
       if(!await element.isEnabled())continue;
       await element.focus();
       try{
        await element.evaluate(el=>Promise.allSettled(el.getAnimations().filter(a=>Number.isFinite(a.effect?.getComputedTiming().endTime)).map(a=>a.finished)));
        result.push({ct,route,role,state:"focus",...await element.evaluate(probe)});
       }finally{await element.blur();}
      }
     }
    }catch(error){missing.push({ct,route,reason:error.name});}
   }
  }finally{await context.close();}
 }
 assert.ok(result.some(r=>r.route==="exchange/"&&r.role==="amount"),"must render a real amount field");
 const canon=new Map(result.filter(r=>r.ct==="CT-03").map(r=>[[r.route,r.role,r.state,r.disabled].join("|"),r]));
 const diff=[];
 for(const row of result){
  const ref=canon.get([row.route,row.role,row.state,row.disabled].join("|"));
  if(!ref||row.ct===ref.ct)continue;
  for(const k of ["bg","img","shadow","opacity"]){
   if(topology(row[k])!==topology(ref[k]))diff.push({ct:row.ct,route:row.route,role:row.role,state:row.state,field:k,actual:row[k],reference:ref[k]});
  }
 }
 await fs.mkdir(artifactDir,{recursive:true});
 await fs.writeFile(artifactDir+"/user-field-action-chroma.json",JSON.stringify({result,missing,diff},null,2));
 console.log("USER_FIELD_ACTION_CHROMA_AUDIT "+JSON.stringify({samples:result.length,missing:missing.length,structureDiffs:diff.length,first:diff.slice(0,12)}));
}
