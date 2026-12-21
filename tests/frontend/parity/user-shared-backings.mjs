import assert from "node:assert/strict";
import fs from "node:fs/promises";
const palette=JSON.parse(await fs.readFile(new URL("../../../frontend/src/design-system/color-theme-registry.json",import.meta.url),"utf8")).themes;

export const userNeutralShade = (themeId, intensity, opacity) => {
  const accent=palette.find(theme=>theme.id===themeId)?.accent;
  assert.ok(accent,themeId+" exists in the independent palette registry");
  return `color-mix(in srgb,color-mix(in srgb,#000000 ${100-intensity}%,${accent} ${intensity}%) ${opacity}%,transparent)`;
};

export async function verifySharedUserBackings({browser,base,settingsKey}){
  const origin=new URL(base).origin;
  const expected={
    "panels/":[
      [".efhc-panels-hero[data-ph='PH-01']",null,"hero"],
      [".efhc-panels-activation-card[data-pa]",[9,86],"flat"],
      [".efhc-panels-hero[data-ph] .efhc-game-stat",[5,96],"flat"],
    ],
    "exchange/":[["input[data-exchange-amount-input]",[5,96],"flat"]],
    "tasks/":[[".efhc-task-card[data-task-card=earning]",[9,86],"flat"]],
    "faq/":[[".efhc-faq-page-head",[9,86],"flat"],[".efhc-faq-search-control > div:first-child",[5,96],"flat"]],
    "support/":[["#efhc-main-content > .efhc-card",[9,86],"flat"]],
    "ranks/":[
      [".efhc-ranks-me-card",[5,98],"linear"],
      [".efhc-ranks-leaderboard-layout",[5,98],"linear"],
    ],
  };
  for(let i=1;i<=10;i++){
    const ct="CT-"+String(i).padStart(2,"0");
    const context=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    try{
      await context.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
      await context.addInitScript(({key,ct})=>{
        localStorage.setItem(key,JSON.stringify({interface_settings_version:4,color_theme_id:ct,lang:"ru",music_enabled:false}));
      },{key:settingsKey,ct});
      const page=await context.newPage();
      for(const [route,items] of Object.entries(expected)){
        await page.goto(base+route,{waitUntil:"domcontentloaded",timeout:25000});
        await page.waitForFunction(value=>document.documentElement.dataset.colorThemeId===value,ct);
        if(route==="tasks/"){
          // The guest/offline export has no authenticated catalog. Reproduce the exact
          // published Tasks card markup inside its actual route and palette shell.
          const root=page.locator(".efhc-tasks-shell[data-tasks-window=shared]");
          await root.waitFor({state:"visible",timeout:12000});
          await root.evaluate(shell=>{
            const grid=shell.querySelector(".efhc-tasks-grid[data-tasks-list-card-layout=compact]");
            const host=grid||shell;
            if(host.querySelector(".efhc-task-card[data-task-card=earning]"))return;
            for(const state of ["is-ready","is-locked"]){
              const node=document.createElement("article");
              node.className="efhc-task-card "+state+" is-claim";
              node.dataset.taskCard="earning";
              node.textContent="Decorative backing fixture";
              host.append(node);
            }
          });
        }
        for(const [selector,color,material] of items){
          const loc=page.locator(selector);
          await loc.first().waitFor({state:"visible",timeout:12000});
          const paints=await loc.evaluateAll((nodes,{spec,accent})=>(nodes[0]?.matches(".efhc-task-card")?nodes:nodes.slice(0,1)).map(el=>{
            const css=getComputedStyle(el);
            let wanted=null;
            if(spec){
              const mix="color-mix(in srgb,#000000 "+(100-spec[0])+"%,"+accent+" "+spec[0]+"%)";
              const probe=document.createElement("span");
              probe.style.backgroundColor="color-mix(in srgb,"+mix+" "+spec[1]+"%, transparent)";
              document.body.append(probe);
              wanted=getComputedStyle(probe).backgroundColor;
              probe.remove();
            }
            return {color:css.backgroundColor,wanted,image:css.backgroundImage,geometry:el.getBoundingClientRect().width};
          }),{spec:color,accent:palette[i-1].accent});
          for(const paint of paints){
          if(color)assert.equal(paint.color,paint.wanted,ct+" "+selector+" neutral foundation and current palette shade");
          if(material==="hero")assert.ok(paint.image.startsWith("radial-gradient(360px 150px")&&paint.image.includes(", linear-gradient("),ct+" default Panels hero uses the same two background layers");
          else if(material==="flat")assert.equal(paint.image,"none",ct+" "+selector+" no extra layer");
          else assert.ok(paint.image.startsWith("linear-gradient(")&&!paint.image.includes("radial-gradient"),ct+" "+selector+" single linear layer");
          assert.ok(paint.geometry>0);
          }
        }
      }
      console.log("USER_SHARED_BACKINGS_PASS "+ct);
    }finally{await context.close();}
  }
}
