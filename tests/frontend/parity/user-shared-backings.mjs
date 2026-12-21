import assert from "node:assert/strict";

export async function verifySharedUserBackings({browser,base,settingsKey}){
  const origin=new URL(base).origin;
  const expected={
    "panels/":[
      [".efhc-panels-hero[data-ph='PH-01']",null,"hero"],
      [".efhc-panels-activation-card[data-pa]",[18,16,33,.86],"flat"],
      [".efhc-panels-hero[data-ph] .efhc-game-stat",[13,11,25,.96],"flat"],
    ],
    "exchange/":[["input[data-exchange-amount-input]",[13,11,25,.96],"flat"]],
    "ranks/":[
      [".efhc-ranks-me-card",[12,10,24,.98],"linear"],
      [".efhc-ranks-leaderboard-layout",[12,10,24,.98],"linear"],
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
        for(const [selector,color,material] of items){
          const loc=page.locator(selector).first();
          await loc.waitFor({state:"visible",timeout:12000});
          const paint=await loc.evaluate(el=>{
            const css=getComputedStyle(el);
            return {color:css.backgroundColor.match(/[\d.]+/g)?.map(Number),image:css.backgroundImage,geometry:el.getBoundingClientRect().width};
          });
          if(color)assert.deepEqual(paint.color,color,ct+" "+selector+" shared surface");
          if(material==="hero")assert.ok(paint.image.startsWith("radial-gradient(360px 150px")&&paint.image.includes(", linear-gradient("),ct+" default Panels hero uses the same two background layers");
          else if(material==="flat")assert.equal(paint.image,"none",ct+" "+selector+" no extra layer");
          else assert.ok(paint.image.startsWith("linear-gradient(")&&!paint.image.includes("radial-gradient"),ct+" "+selector+" single linear layer");
          assert.ok(paint.geometry>0);
        }
      }
      console.log("USER_SHARED_BACKINGS_PASS "+ct);
    }finally{await context.close();}
  }
}
