// Diagnostic only; real customization controls for binding gaps from the broad audit.
import fs from "node:fs/promises";
import assert from "node:assert/strict";
export async function verifyActiveTemplateBindings({browser,base,settingsKey,artifactDir,progressSeeds}) {
 const catalog=JSON.parse(await fs.readFile(new URL("./source-interface-contract.json",import.meta.url),"utf8"));
 const origin=new URL(base).origin;
 const source=await fs.readFile(new URL("../../../frontend/src/lib/settings.ts",import.meta.url),"utf8");
 const deviceKey=source.match(/const DEVICE_VIEW_KEY\s*=\s*"([^"]+)"/)?.[1];
 assert.ok(deviceKey,"device preference owner must be known");
 const routes=[["","PB","pb"],["referrals/","RP","pb"],["panels/portfolio/","PT","pt"]];
 const results=[];
 for(let i=1;i<=10;i++){
  const ct="CT-"+String(i).padStart(2,"0");
  const ctx=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
  try{
   await ctx.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
   const variants={...catalog.DEFAULTS,...Object.fromEntries(routes.map(([,g])=>[g,progressSeeds[g]??catalog.REGISTRY[g].at(-1)]))};
   await ctx.addInitScript(({settingsKey,deviceKey,ct,variants})=>{
    const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",color_theme_id:ct,interface_variants:variants,music_enabled:false});
    if(!localStorage.getItem(deviceKey))localStorage.setItem(deviceKey,prefs);
    if(!localStorage.getItem(settingsKey))localStorage.setItem(settingsKey,prefs);
   },{settingsKey,deviceKey,ct,variants});
   const page=await ctx.newPage();
   for(const [path,g,k] of routes){
    const requested=variants[g],expected=catalog.SOURCE_STYLE[g][requested]||requested;
    const key={ct,g,requested,expected};
    try{
     await page.goto(base+path,{waitUntil:"domcontentloaded",timeout:9000});
     await page.waitForFunction(value=>document.documentElement.dataset.colorThemeId===value,ct,{timeout:4000});
     const surface=page.locator('[data-interface-variant-group="'+g+'"][data-'+k+']').first();
     await surface.waitFor({state:"visible",timeout:4500});
     const physical=await surface.getAttribute("data-"+k);
     await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:"hidden",timeout:5500});
     await page.locator('.efhc-interface-customization-button[data-interface-customization-control="true"]').click({timeout:4500});
     const active=page.locator('[data-interface-variant-group="'+g+'"][data-interface-selection-active="true"][data-'+k+']').first();
     await active.waitFor({state:"visible",timeout:4500});
     const before=await active.getAttribute("aria-label");
     const beforePhysical=await active.getAttribute("data-"+k);
     await active.press("ArrowRight",{timeout:4500});
     const after=await active.getAttribute("aria-label");
     const next=await active.getAttribute("data-"+k);
     results.push({...key,physical,before,after,next,matched:physical===expected,changed:Boolean(before&&after&&before!==after&&next&&next!==beforePhysical)});
    }catch(error){results.push({...key,missing:error.name,matched:false,changed:false});}
   }
  }finally{await ctx.close();}
 }
 await fs.mkdir(artifactDir,{recursive:true});
 await fs.writeFile(artifactDir+"/efhc-active-template-bindings.json",JSON.stringify(results,null,2));
 assert.equal(results.length,30);
 console.log("USER_ACTIVE_TEMPLATE_BINDINGS "+JSON.stringify({cases:results.length,matched:results.filter(x=>x.matched).length,changed:results.filter(x=>x.changed).length,missing:results.filter(x=>x.missing).length,byGroup:Object.fromEntries(routes.map(([,g])=>[g,results.filter(x=>x.g===g).map(x=>[x.ct,x.physical??null,x.next??null,x.matched])]))}));
 return results;
}
