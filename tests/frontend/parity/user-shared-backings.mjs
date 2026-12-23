import assert from "node:assert/strict";
import fs from "node:fs/promises";
const palette=JSON.parse(await fs.readFile(new URL("../../../frontend/src/design-system/color-theme-registry.json",import.meta.url),"utf8")).themes;

export const userNeutralShade = (themeId, intensity, opacity, baseline = '#000000') => {
  const accent=palette.find(theme=>theme.id===themeId)?.accent;
  assert.ok(accent,themeId+" exists in the independent palette registry");
  return `color-mix(in srgb,color-mix(in srgb,${baseline} ${100-intensity}%,${accent} ${intensity}%) ${opacity}%,transparent)`;
};

export async function verifySharedUserBackings({browser,base,settingsKey}){
  const origin=new URL(base).origin;
  const expected={
    "panels/":[
      [".efhc-panels-hero[data-ph='PH-01']",[5,100],"flat"],
      [".efhc-panels-activation-card[data-pa]",[5,100],"flat"],
      [".efhc-panels-hero[data-ph] .efhc-game-stat",[5,100],"flat"],
    ],
    "exchange/":[["input[data-exchange-amount-input]",[5,100],"flat"]],
    "tasks/":[[".efhc-task-card[data-task-card=earning]",[5,100],"flat"]],
    "faq/":[[".efhc-faq-page-head",[5,100],"flat"],[".efhc-faq-search-control > div:first-child",[5,100],"flat"]],
    "support/":[["#efhc-main-content > .efhc-card",[9,86,"#0b0b0b"],"flat"]],
    "ranks/":[
      [".efhc-ranks-me-card",[5,98],"flat"],
      [".efhc-ranks-leaderboard-layout",[5,98],"flat"],
    ],
  };
  for(let i=1;i<=10;i++){
    const ct="CT-"+String(i).padStart(2,"0");
    const context=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    try{
      await context.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
      await context.addInitScript(({key,ct})=>{
        const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,color_theme_id:ct,lang:"ru",music_enabled:false,
          interface_variants:{PH:"PH-01",PA:"PA-05",PT:"PT-01",RT:"RT-01",PC:"PC-09",XH:"XH-01",XC:"XC-01",TG:"TG-01",RG:"RG-01",KG:"KG-01",FQ:"FQ-01",SU:"SU-01",BN:"BN-08",EG:"EG-01"},
          square_theme_restore:ct==="CT-02"?{PT:"PT-01",RT:"RT-01"}:null});
        for(const name of [key,'EFHC_DEVICE_VIEW_PREFERENCES'])if(!localStorage.getItem(name))localStorage.setItem(name,prefs);
      },{key:settingsKey,ct});
      const page=await context.newPage();
      await page.goto(base,{waitUntil:"domcontentloaded",timeout:25000});
      await page.locator(".efhc-game-nav_grid[data-bn]").waitFor({state:"visible",timeout:12000});
      await page.waitForFunction(ct=>document.documentElement.dataset.colorThemeId===ct,ct);
      const nav=await page.locator(".efhc-game-nav_grid[data-bn]").evaluate((el,accent)=>{
        const before=el.dataset.bn;
        const noMotion=document.createElement("style");
        noMotion.textContent=".efhc-game-nav_grid,.efhc-game-nav_grid *{transition:none!important;animation:none!important}";
        document.head.append(noMotion);
        const layouts={"BN-01":[5,96],"BN-02":[5,96],"BN-03":[5,98],"BN-10":[5,100],"BN-13":[5,96],"BN-21":[5,100],"BN-22":null,"BN-23":[5,100]};
        const probe=document.createElement("span");
        document.body.append(probe);
        const color=(spec)=>{
          if(!spec)return "rgba(0, 0, 0, 0)";
          if(spec[0]==="highlight"){probe.style.setProperty("background-color","color-mix(in srgb,"+accent+" 16%,color-mix(in srgb,#000000 95%,"+accent+" 5%))","important");return getComputedStyle(probe).backgroundColor;}
          if(spec[0]==="accent"){
            probe.style.setProperty("background-color","color-mix(in srgb,"+accent+" "+spec[1]+"%,transparent)","important");
            return getComputedStyle(probe).backgroundColor;
          }
          const mix="color-mix(in srgb,"+(spec[2]||"#000000")+" "+(100-spec[0])+"%,"+accent+" "+spec[0]+"%)";
          probe.style.setProperty("background-color",spec[1]===100?mix:"color-mix(in srgb,"+mix+" "+spec[1]+"%,transparent)","important");
          return getComputedStyle(probe).backgroundColor;
        };
        const normalize=v=>{
          const ctx=new OffscreenCanvas(1,1).getContext("2d");
          ctx.fillStyle=v;ctx.fillRect(0,0,1,1);
          return Array.from(ctx.getImageData(0,0,1,1).data).join(",");
        };
        const paint=n=>normalize(getComputedStyle(n).backgroundColor);
        try{return Object.entries(layouts).map(([id,spec])=>{
          el.dataset.bn=id;
          const active=el.querySelector(".efhc-game-nav_item[data-active=true]");
          const inactive=el.querySelector(".efhc-game-nav_item[data-active=false]");
          const icon=active.querySelector(".efhc-game-nav_icon");
          return {id,outer:paint(el),expected:normalize(color(spec)),active:paint(active),inactive:paint(inactive),icon:paint(icon),
            activeExpected:id==="BN-22"?normalize(color(["highlight",100])):null,
            inactiveExpected:id==="BN-22"?normalize(color([5,100])):null,
            iconExpected:["BN-01","BN-02","BN-03","BN-13"].includes(id)?normalize(color(["accent",12])):id==="BN-21"?normalize(color(["highlight",100])):id==="BN-23"?normalize("transparent"):null};
        });}finally{el.dataset.bn=before;probe.remove();noMotion.remove();}
      },palette[i-1].accent);
      assert.equal(nav.length,8);
      for(const row of nav){
        assert.equal(row.outer,row.expected,ct+" "+row.id+" outer panel backing");
        if(row.activeExpected!==null)assert.equal(row.active,row.activeExpected,ct+" "+row.id+" selected tile backing");
        if(row.inactiveExpected!==null)assert.equal(row.inactive,row.inactiveExpected,ct+" "+row.id+" idle tile backing");
        if(row.iconExpected!==null)assert.equal(row.icon,row.iconExpected,ct+" "+row.id+" selected icon backing");
      }
      console.log("USER_NAV_CHROMA_PASS "+ct+" cases="+nav.length);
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
              const mix="color-mix(in srgb,"+(spec[2]||"#000000")+" "+(100-spec[0])+"%,"+accent+" "+spec[0]+"%)";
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
      for(const [route,hostSelector] of [["",".efhc-energy-stage"],["referrals/",".efhc-referrals-shell"]]){
        await page.goto(base+route,{waitUntil:"domcontentloaded",timeout:25000});
        await page.waitForFunction(value=>document.documentElement.dataset.colorThemeId===value,ct);
        const host=page.locator(hostSelector).first();
        await host.waitFor({state:"visible",timeout:12000});
        const rails=await host.evaluate((el,{role,referrals})=>{
          const fixture=document.createElement("div");
          if(referrals)fixture.dataset.interfaceVariantGroup="RP";
          else fixture.dataset.interfaceVariantGroup="PB";
          el.append(fixture);
          const swatch=document.createElement("span");
          swatch.style.setProperty("background-color",role,"important");
          document.body.append(swatch);
          const expected=getComputedStyle(swatch).backgroundColor;
          try{
            return ["PB-01",...Array.from({length:12},(_,i)=>"PB-"+(24+i))].map(pb=>{
              const rail=document.createElement("div");
              rail.className="efhc-energy-progress-track";rail.dataset.pb=pb;
              if(referrals)rail.dataset.referralsProgressBar="true";
              fixture.append(rail);
              const cs=getComputedStyle(rail);
              return {pb,paint:cs.backgroundColor,expected,image:cs.backgroundImage,shadow:cs.boxShadow,border:cs.borderTopColor};
            });
          } finally{fixture.remove();swatch.remove();}
        },{role:route?`color-mix(in srgb,#000000 95%,${palette[i-1].accent} 5%)`:userNeutralShade(ct,4,84,'#0b0b0b'),referrals:!!route});
        assert.equal(rails.length,13);
        for(const row of rails){assert.equal(row.paint,row.expected,ct+" "+(route||"energy")+" "+row.pb+" empty rail backing");if(route){assert.equal(row.image,"none",ct+" empty referral rail no extra image");assert.equal(row.shadow,"none",ct+" empty referral rail no shadow");const alpha=await page.evaluate(value=>{const canvas=new OffscreenCanvas(1,1),ctx=canvas.getContext("2d");ctx.fillStyle=value;ctx.fillRect(0,0,1,1);return ctx.getImageData(0,0,1,1).data[3]},row.border);assert.ok(alpha>=24&&alpha<=27,ct+" referral rail subdued border "+row.border);}}
        console.log("USER_EMPTY_RAIL_PALETTE_PASS "+ct+" route="+(route||"energy")+" cases="+rails.length);
      }
      const shadow="rgba(0, 0, 0, 0.26) 0px 14px 34px 0px";
      for(const route of ["referrals/my/","referrals/active/","referrals/inactive/"]){
        await page.goto(base+route,{waitUntil:"domcontentloaded",timeout:25000});
        await page.waitForFunction(value=>document.documentElement.dataset.colorThemeId===value,ct);
        const root=page.locator(".efhc-referrals-shell").first();
        await root.waitFor({state:"visible",timeout:12000});
        for(const width of [320,390]){
          await page.setViewportSize({width,height:844});
          const parts=await root.evaluate(el=>{
            const nodes=el.matches("[data-referrals-my-route]")?[["tabs",el.querySelector(".efhc-referrals-tabs")]]:
              [["hero",el.querySelector(".efhc-subpage-hero")],["card",el.querySelector("[data-referrals-active-inactive-boundary]")]];
            return nodes.map(([which,node])=>{
              const s=getComputedStyle(node),r=node.getBoundingClientRect();
              return {which,pt:node.dataset.pt,shadow:s.boxShadow,image:s.backgroundImage,geometry:[s.borderRadius,s.paddingBlockStart,s.paddingInlineStart,s.fontSize,r.width,r.height]};
            });
          });
          for(const item of parts){
            if(item.which==="tabs"){assert.equal(item.pt,"PT-01",ct+" shared referral tab geometry");assert.equal(item.shadow,"none",ct+" shared tab has no shadow");}
            else assert.equal(item.shadow,shadow,ct+" "+route+" "+item.which+" retains the CT03 shadow geometry");
            if(item.which==="hero")assert.equal(item.image,"none",ct+" "+route+" hero uses the approved flat 5% plane");
            if(item.which==="card")assert.equal(item.image,"none",ct+" "+route+" list uses the approved flat 5% plane");
            assert.ok(item.geometry.slice(-2).every(n=>n>0));
          }
        }
      }
      console.log("USER_REFERRALS_SUBPAGE_MATERIAL_PASS "+ct+" cases=6");
      console.log("USER_SHARED_BACKINGS_PASS "+ct);
    }finally{await context.close();}
  }
}
