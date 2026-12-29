import assert from "node:assert/strict";
import {readFileSync} from "node:fs";

const palette = JSON.parse(readFileSync(new URL(
  "../../../frontend/src/design-system/color-theme-registry.json", import.meta.url
))).themes;
// OWNER swapped display slots 2 and 10; stable CT IDs/material are unchanged.
const display = ["CT-01","CT-10","CT-03","CT-04","CT-05","CT-06","CT-07","CT-08","CT-09","CT-02"].map(id=>palette.find(theme=>theme.id===id));

async function readShell() {
  await document.fonts.ready;
  const nodes = [".efhc-header-divider", ".efhc-game-header", ".efhc-game-header_balance",
    ".efhc-header-action", "#efhc-main-content", ".efhc-game-nav", ".efhc-game-nav_grid",
    ".efhc-game-nav_item[data-active=true]", ".efhc-interface-customization-button"]
    .map(selector => {
      const node = document.querySelector(selector);
      if (!node || !node.offsetWidth) throw new Error("Missing shell part " + selector);
      return node;
    });
  await Promise.allSettled(nodes.flatMap(node => node.getAnimations())
    .filter(animation => animation instanceof CSSTransition).map(animation => animation.finished));
  const shape = (node, pseudo = null) => {
    const s = getComputedStyle(node, pseudo);
    const structure = value => value.replace(/(?:rgba?|color|oklab|oklch)\([^)]*\)/g, "ink");
    return [s.width, s.height, s.padding, s.margin, s.gap, s.fontFamily, s.fontSize, s.fontWeight,
      s.lineHeight, s.letterSpacing, s.borderWidth, s.borderRadius, s.backdropFilter, structure(s.boxShadow),
      structure(s.backgroundImage), structure(s.textShadow)];
  };
  const nav = nodes[7];
  return {
    accent: getComputedStyle(nodes[1]).getPropertyValue("--efhc-ct-accent").trim().toUpperCase(),
    hs: nodes[1].dataset.hs, bn: nodes[6].dataset.bn,
    parts: [...nodes.map(node => shape(node)), shape(nav, "::before"), shape(nav, "::after")],
  };
}

function readNavVariants(expectedAccent) {
  const grid=document.querySelector(".efhc-game-nav_grid");
  const links=[...grid.querySelectorAll(":scope > button[data-nav-key]")];
  const original=grid.dataset.bn;
  const motion=document.createElement("style");motion.textContent=".efhc-game-nav_grid,.efhc-game-nav_grid *{transition:none!important;animation:none!important}";document.head.append(motion);
  const shape=style=>[style.width,style.height,style.borderTopWidth,style.borderRadius,style.fontSize];
  const transparent=value=>value==="transparent" || /(?:,|\/)\s*0\)$/.test(value);
  try{
    return ["BN-21","BN-22","BN-10","BN-23"].map(id=>{
      grid.dataset.bn=id;
      const r=grid.getBoundingClientRect();
      const s=getComputedStyle(grid);
      const active=links.find(a=>a.getAttribute("aria-current")==="page");
      let canonBacking=null;
      if(id==="BN-23"){
        const probe=document.createElement("span");
        probe.style.cssText="position:absolute;visibility:hidden;background-color:color-mix(in srgb,#000000 95%,"+expectedAccent+" 5%)";
        grid.appendChild(probe);
        const expected=getComputedStyle(probe).backgroundColor;
        probe.remove();
        canonBacking=!transparent(expected)&&s.backgroundColor===expected&&s.backgroundImage==="none";
      }
      return {
        canonBacking,
        tint:id==="BN-23"?s.backgroundColor:null,
        id, shape:[shape(s),...links.map(a=>shape(getComputedStyle(a)))],
        labels:links.map(a=>a.getAttribute("aria-label")),
        iconBackings:links.map(a=>{
          const icon=getComputedStyle(a.querySelector(".efhc-game-nav_icon"));
          const painted=!transparent(icon.backgroundColor)||!/^(?:none)(?:,\s*none)*$/.test(icon.backgroundImage)||icon.boxShadow!=="none";
          return {painted,debug: id==="BN-23"&&painted?[a.dataset.navKey,icon.backgroundColor,icon.backgroundImage,icon.boxShadow,icon.transitionProperty]:null};
        }),
        activeUsesAccent:getComputedStyle(active).color===getComputedStyle(active.querySelector(".efhc-game-nav_label")).color &&
          getComputedStyle(active).color!==getComputedStyle(links.find(a=>a!==active)).color,
        fit:links.map(a=>{
          const b=a.getBoundingClientRect(), label=a.querySelector(".efhc-game-nav_label");
          return {key:a.dataset.navKey, width:b.width,height:b.height, edge:[b.left-r.left,r.right-b.right],label:[label.scrollWidth,label.clientWidth],
            ok:b.left>=r.left-1 && b.right<=r.right+1 && b.width>=44 && b.height>=44 && label.scrollWidth<=label.clientWidth+1};
        }),
        outerEdge:!transparent(s.borderTopColor),
        framed:links.filter(a=>parseFloat(getComputedStyle(a).borderTopWidth)>0&&!transparent(getComputedStyle(a).borderTopColor)).length,
        marker:getComputedStyle(active,"::after").content!=="none",
        dividers:links.filter(a=>parseFloat(getComputedStyle(a).borderInlineEndWidth)>0&&!transparent(getComputedStyle(a).borderInlineEndColor)).length,
      };
    });
  }finally{grid.dataset.bn=original;motion.remove();}
}

async function readCanvas() {
  const shell = document.querySelector(".efhc-independent-shell");
  const main = shell.querySelector("#efhc-main-content");
  const route = main.querySelector(":scope > :is(#profilePage,.efhc-withdraw-shell,.efhc-tasks-shell)");
  return [shell,main,route].map(node => {
    const style = getComputedStyle(node);
    return [style.backgroundImage,style.backgroundColor];
  });
}

export async function verifyUserShellShape({browser, base, settingsKey}) {
  assert.equal(palette.length, 10);
  for (const width of [320, 390]) {
    const context = await browser.newContext({viewport: {width, height: 844}, serviceWorkers: "block"});
    try {
      await context.route("**/*", r => new URL(r.request().url()).origin === new URL(base).origin
        ? r.continue() : r.abort());
      const selections = {HS:"HS-02", BN:"BN-04", PH:"PH-05", PT:"PT-05", FQ:"FQ-04"};
      await context.addInitScript(({settingsKey, selections}) => {
        const prefs = JSON.stringify({interface_settings_version:4, rank_catalog_revision:2,
          lang:"ru", color_theme_id:"CT-01", music_enabled:false,
          interface_variants:{...selections, TG:"TG-04", RG:"RG-13"}});
        for (const key of [settingsKey, "EFHC_DEVICE_VIEW_PREFERENCES"]) {
          if (!localStorage.getItem(key)) localStorage.setItem(key, prefs);
        }
      }, {settingsKey, selections});
      const page = await context.newPage();
      const ready = async ct => {
        await page.waitForFunction(value => document.documentElement.dataset.colorThemeId === value, ct);
        await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:"hidden"});
        await page.locator('[data-tg="TG-01"]').first().waitFor({state:"visible"});
      };
      await page.goto(base + "tasks/", {waitUntil:"domcontentloaded"});
      await ready("CT-01");
      await page.mouse.move(12,12);
      const edit = page.locator(".efhc-interface-customization-button");
      await edit.click();
      const color = page.locator('[data-color-theme-control="true"]');
      let reference,navReference;
      const cleanTints=new Set();
      for (const theme of display) {
        if (reference) await color.click();
        await ready(theme.id);
        if(theme.id==="CT-02"){
          // Explicit individual choices remain available in CT02, where the default is square.
          const hsControl=page.locator('[data-interface-variant-group="HS"]').first();
          const bnControl=page.locator('[data-interface-variant-group="BN"]').first();
          for(let n=0;n<2;n++)await hsControl.press("ArrowRight");
          for(let n=0;n<5;n++)await bnControl.press("ArrowRight");
          await page.locator('[data-interface-variant-group="TG"]').first().press("ArrowRight");
          await page.waitForFunction(()=>document.documentElement.dataset.userSquareHeader==="false"&&document.documentElement.dataset.userSquareNav==="false");
        }
        const {hs,bn,accent,parts} = await page.evaluate(readShell);
        assert.deepEqual([hs,bn,accent], ["HS-06","BN-21",theme.accent.toUpperCase()]);
        reference ??= parts;
        assert.deepEqual(parts, reference, width + "px shell " + theme.id);
        const measured=await page.evaluate(readNavVariants,theme.accent);
        cleanTints.add(measured[3].tint);
        const nav=measured.map(({tint,...shape})=>shape);
        for (const v of nav){
          assert.deepEqual(v.labels,["Energy","Panels","Exchange","Tasks","Referrals","Ranks"]);
          assert.ok(v.fit.every(item=>item.ok),width+" "+theme.id+" "+v.id+" six accessible links fit: "+JSON.stringify(v.fit));
        }
        assert.deepEqual(nav.map(v=>[v.outerEdge,v.framed,v.marker]),[[true,0,true],[false,6,false],[true,0,false],[true,0,false]],theme.id+" retained and clean silhouettes");
        assert.equal(nav[2].dividers,5,theme.id+" restored BN-10 has five interior separators");
        assert.deepEqual(nav[3].shape,nav[0].shape,theme.id+" clean variant keeps the exact #4 geometry");
        assert.deepEqual(nav[3].fit,nav[0].fit,theme.id+" clean variant keeps the same spacing and touch targets");
        assert.equal(nav[0].iconBackings.filter(x=>x.painted).length,1,theme.id+" original #4 keeps active icon tint");
        assert.ok(nav[3].iconBackings.every(value=>!value.painted),theme.id+" new variant has no icon backing; painted links="+JSON.stringify(nav[3].iconBackings));
        assert.equal(nav[3].canonBacking,true,theme.id+" clean variant uses neutral black and only the registry accent");
        assert.equal(nav[3].activeUsesAccent,true,theme.id+" active item remains identifiable without a marker");
        navReference ??=nav;
        assert.deepEqual(nav,navReference,width+" "+theme.id+" only palette changes");

      }
      assert.equal(cleanTints.size,10,width+"px each palette has its own clean navigation shade");
      await edit.click();
      await page.waitForFunction(() =>
        JSON.parse(localStorage.getItem("EFHC_DEVICE_VIEW_PREFERENCES"))?.color_theme_id === "CT-02");
      await page.reload({waitUntil:"domcontentloaded"});
      await ready("CT-02");
      const saved = await page.evaluate(() =>
        JSON.parse(localStorage.getItem("EFHC_DEVICE_VIEW_PREFERENCES")).interface_variants);
      for (const [group,id] of Object.entries({...selections,PH:"PH-24",PT:"PT-04",FQ:"FQ-24",TG:"TG-01",RG:"RG-24"})) {
        assert.equal(saved[group],id,width + "px persisted " + group);
      }
      const {hs,bn} = await page.evaluate(readShell);
      assert.deepEqual([hs,bn],["HS-06","BN-21"]);
      const tasks = await page.evaluate(readCanvas);
      await page.goto(base + "web-profile/", {waitUntil:"domcontentloaded"});
      await page.locator("#profilePage").waitFor({state:"visible"});
      await page.waitForFunction(() => document.documentElement.dataset.colorThemeId === "CT-02");
      const profile = await page.evaluate(readCanvas);
      const gap = await page.locator("#profilePage").evaluate(root => getComputedStyle(root).rowGap);
      assert.equal(gap,"10px",width+"px Profile first-level spacing");
      assert.equal(tasks[0][0],"none",width+"px Tasks has the approved even canvas");
      assert.equal(profile[0][0],"none",width+"px Profile has the approved even canvas");
      assert.equal(profile[0][1],tasks[0][1],width+"px Profile and Tasks use the same current palette canvas");
      assert.deepEqual(tasks[1],profile[1],width+"px both pages keep a transparent main backing");
      assert.deepEqual(profile[1],["none","rgba(0, 0, 0, 0)"],width + "px no second gradient inside the shell");
      assert.deepEqual(profile[2],["none","rgba(0, 0, 0, 0)"]);
      await page.goto(base + "withdraw/", {waitUntil:"domcontentloaded"});
      await page.locator('[data-withdraw-action="connect-wallet"]').waitFor({state:"visible"});
      await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:"hidden"});
      await edit.click();
      assert.deepEqual(await page.evaluate(readCanvas),tasks,width + "px Withdraw keeps the shared non-pilot canvas");
      const glows = new Set();
      const fills = [new Set(),new Set()];
      for (const theme of [display.at(-1),...display.slice(0,-1)]) {
        await page.waitForFunction(ct => document.documentElement.dataset.colorThemeId === ct, theme.id);
        const canvas=(await page.evaluate(readCanvas))[0];
        assert.equal(canvas[0],"none",theme.id+" uniform canvas, no decorative glow");
        glows.add(canvas[1]);
        const actions = await page.evaluate(async () => {
          const buttons = ["connect-wallet","create"].map(action =>
            document.querySelector('[data-withdraw-action="' + action + '"]'));
          for (const button of buttons) button.getBoundingClientRect();
          await Promise.allSettled(buttons.flatMap(button => button.getAnimations())
            .filter(animation => animation instanceof CSSTransition).map(animation => animation.finished));
          return buttons.map(button => {
            const style = getComputedStyle(button);
            return [button.disabled, style.borderTopColor, style.backgroundColor];
          });
        });
        const rgb = [1,3,5].map(i => parseInt(theme.accent.slice(i,i+2),16)).join(", ");
        for (const [i,[disabled,border,fill]] of actions.entries()) {
          assert.equal(disabled,i === 1,theme.id + " guest action state");
          assert.equal(border,`rgba(${rgb}, ${i === 1 ? 0.42 : 0.18})`,theme.id + " action edge");
          fills[i].add(fill);
        }
        await color.click();
      }
      assert.equal(glows.size,10,width + "px palette-specific shell tint");
      for (const colors of fills) assert.equal(colors.size,10,width + "px Withdraw action fills");
    } finally {
      await context.close();
    }
  }
}
