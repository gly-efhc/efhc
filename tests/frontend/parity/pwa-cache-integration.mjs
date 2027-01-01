/** Browser integration against the real Next static export and actual Chromium SW.
 * This is an ephemeral local Pages test; never publish, touch production,
 * prime financial data or grant Admin privileges.
 */
import assert from "node:assert/strict";
import { readFile, writeFile, mkdir, unlink, utimes, stat } from "node:fs/promises";
import path from "node:path";
import { createRequire } from "node:module";
import { localPagesBase } from "./pages-base.mjs";
import { runLocalizedLabelAudit } from "./localized-label-audit.mjs";
import { verifyUserShellShape } from "./user-shell-shape.mjs";
import { verifyFoundThemeControls, verifyPanelsThemeShape } from "./theme-found-controls.mjs";
import { userNeutralShade, verifySharedUserBackings } from "./user-shared-backings.mjs";
import { verifyOrdinaryHubAcrossThemes } from "./header-material.mjs";
import { verifyWithdrawFeedback } from "./withdraw-feedback-placement.mjs";
import { verifyAdminPanelCardParity, verifyAdminStorageParity } from "./admin-panel-card-parity.mjs";
import { verifyTelegramNativeCache } from "./telegram-device-cache.mjs";

const { chromium } = createRequire(process.env.EFHC_BROWSER_TOOLS || new URL('../../../frontend/package.json',import.meta.url))("playwright-core");
const base = localPagesBase();
const origin = new URL(base).origin;
const root = process.env.EFHC_PWA_EXPORT_DIR;
if (!root || !path.isAbsolute(root)) throw new Error("EFHC_PWA_EXPORT_DIR required");
const artifactDir = process.env.EFHC_PARITY_ARTIFACTS || "/tmp/efhc-persistence-artifacts";
const exportConfig = JSON.parse(await readFile(path.join(root,"pwa-build.json"),"utf8"));
// Resolve the persisted namespaces from their production owners: the browser
// test must not introduce duplicate version-labelled storage identities.
async function persistedKeyFromSource(filename) {
  const source = await readFile(new URL(`../../../frontend/src/lib/${filename}`, import.meta.url), "utf8");
  const match = source.match(/\bconst KEY\s*=\s*["']([^"']+)["']\s*;/);
  assert.ok(match?.[1], `Production persistence key missing from ${filename}`);
  return match[1];
}
const ownerCacheKey = await persistedKeyFromSource("userDataCache.ts");
const settingsKey = await persistedKeyFromSource("settings.ts");
const authSessionKey = (await readFile(new URL("../../../frontend/src/lib/auth-session.ts",import.meta.url),"utf8"))
  .match(/\bconst STORAGE_KEY\s*=\s*["']([^"']+)["']/)?.[1];
assert.ok(authSessionKey,"Auth credential storage key must be found in its owning source");
await mkdir(artifactDir, {recursive:true});
const browser = await chromium.launch({
  executablePath: process.env.CHROME_BIN || "/usr/bin/chromium",
  args: ["--no-sandbox", "--disable-dev-shm-usage"],
});
const context = await browser.newContext({
  viewport: {width:390,height:844},
  serviceWorkers: "allow",
});
let page = await context.newPage();
page.setDefaultTimeout(20000);
const results = [];
const errors = [];
page.on("pageerror", error => errors.push(String(error.message)));
await context.route("**/*", route => new URL(route.request().url()).origin === origin
  ? route.continue() : route.abort());
const boundedSerwistPhase = async (name, action, timeoutMs=15000) => {
  console.log("PWA_SERWIST_I35_BEGIN",name);
  let timer;
  try {
    const result=await Promise.race([
      Promise.resolve().then(action),
      new Promise((_,reject)=>{timer=setTimeout(()=>
        reject(Error("PWA_SERWIST_I35_TIMEOUT "+name+" "+timeoutMs+"ms")),timeoutMs);}),
    ]);
    console.log("PWA_SERWIST_I35_PASS",name);
    return result;
  } catch(error) {
    console.error("PWA_SERWIST_I35_FAIL",name,String(error));
    throw error;
  } finally {clearTimeout(timer);}
};

const verifyOfflineSplashReload=async(tab,phase)=>{
  // Playwright may report a null navigation response when Service Workers
  // handle the request. Prove a fresh document and the real EFHC splash,
  // not just a successful call to page.reload().
  await tab.evaluate(()=>{window.efhcOfflineReloadWitness=true;});
  let navigationError=null;
  try {
    await boundedSerwistPhase(phase,()=>tab.reload({
      waitUntil:"domcontentloaded",timeout:15000,
    }),19000);
  } catch(error) {navigationError=String(error);}
  // Chromium may commit a fresh offline SW document after Playwright has
  // rejected the navigation handle. Wait for the document proof itself:
  // the old page still has the witness and therefore cannot pass this gate.
  const documentProof=await boundedSerwistPhase(phase+".document.ready",()=>
    tab.waitForFunction(()=>window.efhcOfflineReloadWitness!==true &&
      Boolean(navigator.serviceWorker.controller) &&
      Boolean(document.querySelector(".efhc-entry-splash_content")),
      null,{timeout:12000}),16000);
  await documentProof.dispose();
  const state=await tab.evaluate(()=>({
    path:location.pathname,
    freshDocument:window.efhcOfflineReloadWitness!==true,
    controller:Boolean(navigator.serviceWorker.controller),
    controllerScript:navigator.serviceWorker.controller?.scriptURL||null,
    splash:Boolean(document.querySelector(".efhc-entry-splash_content")),
    title:document.title,
  })).catch(error=>({inspectionError:String(error)}));
  console.log("PWA_SERWIST_OFFLINE_RELOAD",phase,
    JSON.stringify({navigationError,state}));
  assert.equal(state.path,new URL(base).pathname+"offline.html");
  assert.equal(state.freshDocument,true,"Offline navigation must create a new document");
  assert.equal(state.controller,true,"The installed Serwist worker must control the offline page");
  assert.equal(new URL(state.controllerScript).pathname,
    new URL(base).pathname+"sw.js","The correct scoped worker must control the document");
  assert.equal(state.splash,true,"The existing EFHC splash must render offline");
  // Chromium sometimes reports ERR_ABORTED to Playwright even after it has
  // committed the new Service Worker document. A browser-level success is
  // proven above, independently of the nullable/rejected navigation handle.
  // Never accept any other navigation failure or a missing real document.
  if(navigationError) {
    assert.match(navigationError,/net::ERR_ABORTED/,
      "A non-abort browser navigation failure must fail the offline test");
    console.log("PWA_SERWIST_NAVIGATION_HANDLE_ABORTED_AFTER_DOCUMENT_COMMIT",phase);
  }
  return state;
};

const targetedChecks = JSON.parse(process.env.EFHC_PWA_TARGETED_CHECKS || "[]");
assert.ok(Array.isArray(targetedChecks) && targetedChecks.every(name=>typeof name==="string"),"Valid targeted preview names");
// Independently isolated browser contexts retain all failures; shared state is fail-fast.
let isolatedReviewStage = true;
const isolatedFailures = [];
const check = async (name,fn) => {
  if(targetedChecks.length && !targetedChecks.includes(name))return;
  try {
    await fn();
    results.push({name,status:"PASS"});
    console.log("PWA_INTEGRATION_PASS "+name);
  } catch (error) {
    results.push({name,status:"FAIL",reason:String(error)});
    console.error("PWA_INTEGRATION_FAIL "+name, String(error));
    if(targetedChecks.length || !isolatedReviewStage || !browser.isConnected()) throw error;
    isolatedFailures.push({name,reason:String(error)});
  }
};
try {
  await check("Telegram DeviceStorage restores confirmed Energy after fresh WebView and sleeping API",()=>verifyTelegramNativeCache({browser,base,authSessionKey}));
  await check("OWNER Admin panels match USER PC05 cards across themes and widths",()=>verifyAdminPanelCardParity({browser,base,settingsKey,ownerCacheKey,authSessionKey}));
  await check("OWNER Admin storage displays truthful local capacity, TEST fixture and confirmed stale values",()=>verifyAdminStorageParity({browser,base,settingsKey,ownerCacheKey,authSessionKey}));
  await check("OWNER Withdraw feedback remains stable across three templates",()=>verifyWithdrawFeedback({browser,base,settingsKey,ownerCacheKey}));
  await check("OWNER square USER forms: CT02 preset, individual override and restoration",async()=>{
    const iso=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    try {
      await iso.route("**/*",r=>{
        const req=r.request(),url=new URL(req.url());
        if(/\/(?:api\/)?hub\/links\/?$/.test(url.pathname)){
          const headers={"access-control-allow-origin":origin,"access-control-allow-credentials":"true","access-control-allow-methods":"GET,OPTIONS","access-control-allow-headers":req.headers()["access-control-request-headers"]||"*"};
          if(req.method()==="OPTIONS")return r.fulfill({status:204,headers});
          if(req.method()==="GET")return r.fulfill({status:200,headers,json:[{id:1,code:"efhc_buy",title:"Shop",url:"/hub/efhc-handoff",target_kind:"external_url",open_mode:"external_browser",sort_order:10,is_active:true},{id:2,code:"efhc_ceo",title:"CEO",url:"https://example.com/owner",target_kind:"external_url",open_mode:"external_browser",sort_order:20,is_active:true}]});
          return r.abort();
        }
        return url.origin===origin?r.continue():r.abort();
      });
      await iso.addInitScript(key=>{if(!localStorage.getItem(key)){const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",color_theme_id:"CT-01",music_enabled:false,interface_variants:{PH:"PH-07",HS:"HS-02",BN:"BN-04",FQ:"FQ-02",PT:"PT-05",RT:"RT-02"}});for(const k of [key,"EFHC_DEVICE_VIEW_PREFERENCES"])localStorage.setItem(k,prefs);}},settingsKey);
      const tab=await iso.newPage();await tab.goto(base+"panels/",{waitUntil:"domcontentloaded",timeout:25000});
      await tab.locator(".efhc-entry-splash[aria-hidden=false]").waitFor({state:"hidden"});
      const edit=tab.locator(".efhc-interface-customization-button"),color=tab.locator("[data-color-theme-control=true]");
      await edit.click();
      const displayOrder=["CT-01","CT-10","CT-03","CT-04","CT-05","CT-06","CT-07","CT-08","CT-09","CT-02"];
      assert.deepEqual(await tab.locator("[data-color-theme-indicators] > [data-color-theme-id]").evaluateAll(nodes=>nodes.map(n=>n.dataset.colorThemeId)),displayOrder);
      for(const id of displayOrder.slice(1)){
        await color.click();
        await tab.waitForFunction(value=>document.documentElement.dataset.colorThemeId===value,id);
        if(id==="CT-10")assert.equal(await tab.evaluate(()=>document.documentElement.dataset.userSquarePage),"false","old gold theme remains ordinary in slot 2");
      }
      await tab.waitForFunction(()=>document.documentElement.dataset.colorThemeId==="CT-02"&&document.documentElement.dataset.userSquarePage==="true");
      for(const selector of [".efhc-panels-hero",".efhc-game-header_profile",".efhc-game-header_balance",".efhc-game-nav_grid"]){const loc=tab.locator(selector).first();await loc.waitFor({state:"visible"});assert.equal(await loc.evaluate(n=>getComputedStyle(n).borderTopLeftRadius),"0px",selector);}
      const square = async selector => {
        const loc=tab.locator(selector);await loc.first().waitFor({state:"visible"});
        for(const radii of await loc.evaluateAll(nodes=>nodes.map(n=>{const s=getComputedStyle(n);return [s.borderTopLeftRadius,s.borderTopRightRadius,s.borderBottomLeftRadius,s.borderBottomRightRadius]})))assert.deepEqual(radii,["0px","0px","0px","0px"],selector);
      };
      await square(".efhc-game-header_actions > .efhc-header-action");
      await square("[data-panels-portfolio-entrypoint]");
      await tab.locator("[data-interface-variant-group=PH]").first().press("ArrowRight");
      await tab.waitForFunction(()=>document.documentElement.dataset.userSquarePage==="false"&&document.documentElement.dataset.userSquareHeader==="true");
      await edit.click();await tab.reload({waitUntil:"domcontentloaded"});
      await tab.waitForFunction(()=>document.documentElement.dataset.colorThemeId==="CT-02"&&document.documentElement.dataset.userSquarePage==="false");
      await tab.goto(base+"panels/portfolio/",{waitUntil:"domcontentloaded"});
      await tab.locator('.efhc-panels-tabs[data-pt="PT-10"]').waitFor({state:"visible"});
      await square('.efhc-panels-tabs[data-pt="PT-10"]');await square('.efhc-panels-tabs[data-pt="PT-10"] > button');
      await tab.goto(base+"exchange/",{waitUntil:"domcontentloaded"});await tab.waitForFunction(()=>document.documentElement.dataset.userSquarePage==="true");
      await square("[data-exchange-withdraw-entrypoint]");await square("input[data-exchange-amount-input]");
      await tab.goto(base+"referrals/",{waitUntil:"domcontentloaded"});await tab.waitForFunction(()=>document.documentElement.dataset.userSquarePage==="true");
      await square("[data-referrals-my-entrypoint]");
      await tab.goto(base+"referrals/my/",{waitUntil:"domcontentloaded"});await tab.waitForFunction(()=>document.documentElement.dataset.userSquarePage==="true");
      await tab.locator('[data-referrals-tab-template="RT-04"]').waitFor({state:"visible"});
      await square('[data-referrals-tab-template="RT-04"]');await square('[data-referrals-tab-template="RT-04"] > button');
      await tab.locator(".efhc-entry-splash[aria-hidden=false]").waitFor({state:"hidden"});await edit.click();
      await tab.locator('[data-interface-variant-group="RT"]').press("ArrowRight");await tab.locator('[data-referrals-tab-template="RT-05"]').waitFor({state:"visible"});await edit.click();
      await tab.goto(base+"panels/portfolio/",{waitUntil:"domcontentloaded"});await tab.locator('.efhc-panels-tabs[data-pt="PT-10"]').waitFor({state:"visible"});
      await tab.goto(base+"withdraw/",{waitUntil:"domcontentloaded"});await tab.waitForFunction(()=>document.documentElement.dataset.userSquarePage==="true");
      // OWNER 29.12: only the Withdraw amount and create controls follow CSV
      // corners in every palette, including CT02. Other square frames stay square.
      const corners = async selector => tab.locator(selector).evaluate(n => {
        const c = getComputedStyle(n);
        return [c.borderTopLeftRadius, c.borderTopRightRadius, c.borderBottomRightRadius, c.borderBottomLeftRadius];
      });
      const csvCorners = await corners('[data-history-export="csv-server-side"]');
      assert.ok(csvCorners.every(r => parseFloat(r) > 0), "CSV remains rounded");
      assert.deepEqual(await corners("input[data-withdraw-amount-input]"), csvCorners, "Withdraw amount follows CSV corners");
      assert.deepEqual(await corners('[data-withdraw-action="create"]'), csvCorners, "Withdraw create follows CSV corners");
      assert.ok(parseFloat(await tab.locator(".efhc-withdraw-max-cta").evaluate(n=>getComputedStyle(n).borderTopLeftRadius))>0,"MAX remains rounded");
      for(const selector of [".efhc-withdraw-hero",".efhc-withdraw-create-card",".efhc-withdraw-requests-history",".efhc-withdraw-export-card"]){const loc=tab.locator(selector);await loc.waitFor({state:"visible"});const frame=await loc.evaluate(n=>{const s=getComputedStyle(n);return [s.borderTopLeftRadius,s.borderTopWidth,s.borderRightWidth,s.borderBottomWidth,s.borderLeftWidth,s.borderLeftColor,s.borderRightColor]});assert.deepEqual(frame.slice(0,5),["0px","1px","1px","1px","1px"],selector);assert.ok(frame.slice(5).every(c=>c!=="rgba(0, 0, 0, 0)"),selector+" complete square frame");}
      await tab.goto(base+"hub/",{waitUntil:"domcontentloaded"});await tab.waitForFunction(()=>document.documentElement.dataset.userSquarePage==="true");
      const hub=tab.locator('[data-hu-selection="HU-24"]');await hub.waitFor({state:"visible"});
      await square(".efhc-hub-choice");
      const hubUrl=tab.url();await tab.locator(".efhc-entry-splash[aria-hidden=false]").waitFor({state:"hidden"});await edit.click();
      const hubControl=tab.locator('[data-interface-variant-group="HU"]');
      await hubControl.press("ArrowRight");await tab.locator('[data-hu-selection="HU-01"]').waitFor({state:"visible"});
      assert.equal(await tab.evaluate(()=>document.documentElement.dataset.userSquarePage),"false");
      await tab.locator(".efhc-hub-choice").first().click();
      await hub.waitFor({state:"visible"});await square(".efhc-hub-choice");
      assert.equal(tab.url(),hubUrl,"editing HUB does not launch its link");
      assert.equal(await tab.locator(".efhc-hub-choice").count(),2);
      await edit.click();
      await tab.goto(base+"web-profile/",{waitUntil:"domcontentloaded"});await tab.waitForFunction(()=>document.documentElement.dataset.userSquarePage==="true");
      const assertProfileWidth=async()=>{
        await tab.locator('#profilePage > .source-profile-topbar').waitFor({state:"visible"});
        await tab.waitForFunction(()=>{
          const top=document.querySelector("#profilePage > .source-profile-topbar"), nav=document.querySelector(".efhc-game-nav_grid");
          if(!top||!nav)return false;
          const a=top.getBoundingClientRect(),b=nav.getBoundingClientRect();
          return Math.abs(a.left-b.left)<=1&&Math.abs(a.right-b.right)<=1;
        });
        const aligned=await tab.evaluate(()=>{
          const nav=document.querySelector(".efhc-game-nav_grid").getBoundingClientRect();
          const frames=[...document.querySelectorAll("#profilePage > .source-profile-topbar,#profilePage > .source-profile-hero,#profilePage > [data-profile-primary-navigation],#profilePage [data-profile-main-data],#profilePage .source-profile-settings-card,#profilePage .efhc-profile-provider-entry")];
          return frames.map(el=>{const a=el.getBoundingClientRect();return {name:el.className,left:Math.abs(a.left-nav.left),right:Math.abs(a.right-nav.right)};});
        });
        assert.ok(aligned.length>=3&&aligned.every(x=>x.left<=1&&x.right<=1),JSON.stringify(aligned));
      };
      await assertProfileWidth();
      const language=tab.locator("#profilePage .source-profile-language-button");
      await square("#profilePage .source-profile-language-button");await language.click();
      await square("#profilePage .source-profile-language-menu");await tab.mouse.click(4,4);
      await tab.locator("#profilePage .source-profile-language-menu").waitFor({state:"hidden"});
      await tab.locator('[data-profile-settings-entry="interface-card"]').click();
      await square('[data-modal-surface="profile-settings"] > .efhc-modal-sheet');
      await tab.locator('[data-modal-surface="profile-settings"] .efhc-modal-close').click();
      await tab.locator('[data-modal-surface="profile-settings"]').waitFor({state:"hidden"});
      await tab.locator('.efhc-game-header_actions [data-action="Deposit"]').click();
      await square('[data-modal-reference-layout="deposit"] > .efhc-modal-sheet');
      await tab.locator('[data-modal-reference-layout="deposit"] .efhc-modal-close').click();
      await tab.locator('[data-modal-reference-layout="deposit"]').waitFor({state:"hidden"});
      await tab.goto(base+"faq/",{waitUntil:"domcontentloaded"});await tab.waitForFunction(()=>document.documentElement.dataset.userSquarePage==="true");
      assert.equal(await tab.locator(".efhc-faq-page-head").first().evaluate(n=>getComputedStyle(n).borderTopLeftRadius),"0px");
      await tab.locator(".efhc-entry-splash[aria-hidden=false]").waitFor({state:"hidden"});await edit.click();
      for(const id of ["CT-01","CT-10","CT-03"]){await color.click();await tab.waitForFunction(value=>document.documentElement.dataset.colorThemeId===value,id);}
      await tab.waitForFunction(()=>document.documentElement.dataset.colorThemeId==="CT-03"&&document.documentElement.dataset.userSquareHeader==="false");await edit.click();
      const saved=await tab.evaluate(()=>JSON.parse(localStorage.getItem("EFHC_DEVICE_VIEW_PREFERENCES")));
      for(const [group,id] of Object.entries({PH:"PH-07",HS:"HS-02",BN:"BN-04",FQ:"FQ-02",PT:"PT-05",RT:"RT-02",HU:"HU-01"}))assert.equal(saved.interface_variants[group],id,"restored "+group);
      assert.equal(saved.square_theme_restore,null);
      await tab.goto(base+"web-profile/",{waitUntil:"domcontentloaded"});
      await tab.waitForFunction(()=>document.documentElement.dataset.userSquarePage==="false");
      await tab.locator("#profilePage .source-profile-language-button").waitFor({state:"visible"});
      await assertProfileWidth();
      assert.ok(parseFloat(await tab.locator("#profilePage .source-profile-language-button").evaluate(n=>getComputedStyle(n).borderTopLeftRadius))>0,"normal profile language row rounded");
      await tab.locator(".efhc-entry-splash[aria-hidden=false]").waitFor({state:"hidden"});await edit.click();
      const profileControl=tab.locator('[data-interface-variant-group="PM"]').first();
      await tab.locator('#profilePage[data-profile-template="PM-01"]').waitFor({state:"visible"});
      // Six approved candidates now sit between PM-01 and the square PM-24.
      await profileControl.press("ArrowLeft");
      await tab.locator('#profilePage[data-profile-template="PM-24"]').waitFor({state:"visible"});
      await tab.waitForFunction(()=>document.documentElement.dataset.userSquarePage==="true");await edit.click();
      await square("#profilePage .source-profile-language-button");
      await tab.locator('[data-profile-settings-entry="interface-card"]').click();
      const normalSheet=tab.locator('[data-modal-surface="profile-settings"] > .efhc-modal-sheet');
      await normalSheet.waitFor({state:"visible"});
      assert.ok(parseFloat(await normalSheet.evaluate(n=>getComputedStyle(n).borderTopLeftRadius))>0,"manual square profile in CT03 does not square independent Settings modal");

    } finally {await iso.close();}
  });
  await check("Admin shares the selected player Header and active palette without applying USER layout to Admin",async()=>{
    const ctx=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    try{
      await ctx.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
      const tab=await ctx.newPage();
      const deviceKey=(await readFile(new URL("../../../frontend/src/lib/settings.ts",import.meta.url),"utf8")).match(/\bconst DEVICE_VIEW_KEY\s*=\s*["']([^"']+)["']/)?.[1];
      assert.ok(deviceKey,"shared saved preferences identity");
      await tab.goto(base+"panels/",{waitUntil:"domcontentloaded",timeout:25000});
      const measures=[];
      for(const [ct,hs] of Array.from({length:10},(_,i)=>[`CT-${String(i+1).padStart(2,"0")}`,["HS-01","HS-02","HS-05"][i%3]])){
        await tab.evaluate(({settingsKey,deviceKey,ct,hs})=>{
          const raw=JSON.stringify({lang:"ru",color_theme_id:ct,global_theme_id:ct.slice(3),interface_settings_version:4,interface_variants:{HS:ct==="CT-02"?"HS-24":hs},square_theme_restore:ct==="CT-02"?{}:null,music_enabled:false});
          sessionStorage.setItem(settingsKey,raw);
          localStorage.setItem(deviceKey,raw);
        },{settingsKey,deviceKey,ct,hs});
        await tab.goto(base+"panels/",{waitUntil:"domcontentloaded",timeout:25000});
        const header=tab.locator(".efhc-game-header");
        await header.waitFor({state:"visible"});
        await tab.waitForFunction(id=>document.documentElement.dataset.colorThemeId===id,ct);
        const paint=()=>header.evaluate(el=>{
          const nodes=[el.closest(".efhc-header-divider"),el,el.querySelector(".efhc-game-header_profile"),el.querySelector(".efhc-game-header_balance"),...el.querySelectorAll("[data-action]")];
          return {hs:el.dataset.hs,parts:nodes.map(node=>{const s=getComputedStyle(node),r=node.getBoundingClientRect();
            return {action:node.getAttribute("data-action"),bg:s.backgroundColor,image:s.backgroundImage,stroke:s.borderBottomColor,ink:s.color,font:s.fontSize,radius:s.borderTopLeftRadius,shape:[Math.round(r.width),Math.round(r.height)]};
          })};
        });
        const user=await paint();
        await tab.goto(base+"admin/",{waitUntil:"domcontentloaded",timeout:25000});
        await header.waitFor({state:"visible"});
        const root=tab.locator(".efhc-independent-shell");
        await root.filter({has:header}).waitFor({state:"attached"});
        const admin=await paint();
        assert.equal(await root.getAttribute("data-interface-app-mode"),"admin");
        assert.equal(await root.getAttribute("data-color-theme-id"),null,"USER layout attribute must not reach Admin content");
        assert.equal(await root.getAttribute("data-admin-header-color-theme-id"),ct,"Admin active palette selection");
        assert.equal(await tab.evaluate(()=>document.documentElement.dataset.adminActiveColorThemeId),ct);
        console.log("SHARED_HEADER_COMPARISON",JSON.stringify({ct,user,admin}));
        assert.equal(admin.hs,user.hs,ct+" same selected Header variant");
        assert.deepEqual(admin.parts,user.parts,ct+" same visible Header materials, actions and geometry");
        const palettePaint=await root.evaluate((shell,ct)=>{
          // The anonymous Admin body is deliberately unavailable. Probe actual delivered CSS
          // with the canonical progress classes, without injecting a session or making an API call.
          const fixture=document.createElement("section");
          fixture.className="efhc-admin-shell";
          fixture.dataset.adminPageMarker="ADM-00";
          fixture.innerHTML='<h1>Административная панель</h1><div class="efhc-admin-home-bank-charts"><article data-bank-chart="reserve"><div><i></i></div></article><article data-bank-chart="circulation"><div><i></i></div></article></div>';
          shell.append(fixture);
          const probe=document.createElement("span");
          fixture.append(probe);
          try{
            probe.style.setProperty("color","var(--efhc-admin-canon-accent)","important");
            probe.style.setProperty("background-color","var(--efhc-admin-canon-canvas)","important");
            const actual=getComputedStyle(probe),color=actual.color,plane=actual.backgroundColor;
            const swatch=document.createElement("span");
            fixture.append(swatch);
            swatch.style.setProperty("color","var(--efhc-admin-palette-accent)","important");
            swatch.style.setProperty("background-color","color-mix(in srgb,#000000 95%,var(--efhc-admin-palette-accent) 5%)","important");
            const expected=getComputedStyle(swatch);
            return {color,plane,expectedColor:expected.color,expectedPlane:expected.backgroundColor,
              fills:[...fixture.querySelectorAll("article i")].map(el=>getComputedStyle(el).backgroundColor),
              rails:[...fixture.querySelectorAll("article > div")].map(el=>getComputedStyle(el).backgroundColor),
              compact:getComputedStyle(fixture).getPropertyValue("--efhc-admin-compact-title").trim()};
          }finally{fixture.remove();}
        },ct);
        assert.deepEqual([palettePaint.color,palettePaint.plane],[palettePaint.expectedColor,palettePaint.expectedPlane],ct+" Admin palette roles");
        assert.deepEqual(palettePaint.fills,["rgb(88, 199, 180)","rgb(167, 139, 250)"],ct+" fixed progress filling");
        assert.deepEqual(palettePaint.rails,["rgba(7, 10, 18, 0.98)","rgba(7, 10, 18, 0.98)"],ct+" fixed progress rails");
        assert.ok(palettePaint.compact,ct+" compact Admin title role");
        measures.push(ct);
      }
      assert.equal(measures.length,10);
    }finally{await ctx.close();}
  });
  await check("OWNER Withdraw third flat summary variant",async()=>{
    const palette=JSON.parse(await readFile(new URL("./source-interface-contract.json",import.meta.url),"utf8")).COLOR_THEME_CATALOG;
    for(const {id:ct} of palette){
      const iso=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
      try {
        await iso.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
        await iso.addInitScript(({key,ct})=>{const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",color_theme_id:ct,interface_variants:{WD:"WD-25"},square_theme_restore:ct==="CT-02"?{}:null,music_enabled:false});for(const k of [key,"EFHC_DEVICE_VIEW_PREFERENCES"])localStorage.setItem(k,prefs);},{key:settingsKey,ct});
        const tab=await iso.newPage();await tab.goto(base+"withdraw/",{waitUntil:"domcontentloaded",timeout:25000});
        await tab.locator('.efhc-withdraw-shell[data-wd="WD-21"]').waitFor({state:"visible"});
        for(const width of [320,390]){
          await tab.setViewportSize({width,height:844});
          const result=await tab.locator(".efhc-withdraw-summary-list").evaluate(el=>{const rows=[...el.querySelectorAll(".efhc-withdraw-summary-row")].map(r=>{const label=r.querySelector(".efhc-withdraw-summary-label"),value=r.querySelector(".efhc-withdraw-summary-value"),a=label.getBoundingClientRect(),b=value.getBoundingClientRect();return {right:getComputedStyle(value).textAlign,paired:a.right<=b.left+.5,divider:getComputedStyle(r).borderBottomWidth,inside:b.right<=el.getBoundingClientRect().right+.5};});return {border:getComputedStyle(el).borderTopWidth,head:getComputedStyle(el.closest(".efhc-withdraw-hero").querySelector(".efhc-game-hero_head")).borderBottomWidth,rows};});
          assert.equal(result.border,"0px");assert.equal(result.head,"1px");assert.deepEqual(result.rows,[{right:"right",paired:true,divider:"1px",inside:true},{right:"right",paired:true,divider:"0px",inside:true}],ct+" "+width);
        }
      }finally{await iso.close();}
    }
  });
  await check("OWNER Withdraw request filter disclosure",async()=>{
    const palette=JSON.parse(await readFile(new URL("./source-interface-contract.json",import.meta.url),"utf8")).COLOR_THEME_CATALOG;
    for(const {id:ct} of palette){
      const iso=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
      try {
        await iso.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
        await iso.addInitScript(({key,ct})=>{const value=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",color_theme_id:ct,interface_variants:{WD:"WD-01"},square_theme_restore:ct==="CT-02"?{}:null,music_enabled:false});for(const k of [key,"EFHC_DEVICE_VIEW_PREFERENCES"])localStorage.setItem(k,value);},{key:settingsKey,ct});
        const tab=await iso.newPage();await tab.goto(base+"withdraw/",{waitUntil:"domcontentloaded",timeout:25000});
        const root=tab.locator("[data-withdraw-filter-root]"),trigger=root.locator("[data-withdraw-filter-trigger]"),all=root.locator('[data-withdraw-filter-option="all"]');
        await trigger.waitFor({state:"visible"});
        const empty=tab.locator("[data-withdraw-empty-text]");await empty.waitFor({state:"visible",timeout:12000});
        assert.deepEqual(await empty.evaluate(el=>{const s=getComputedStyle(el);return [s.borderTopWidth,s.backgroundColor,s.backgroundImage,s.fontWeight]}),["0px","rgba(0, 0, 0, 0)","none","400"],ct+" plain empty message");
        for(const width of [320,390]){
          await tab.setViewportSize({width,height:844});assert.equal(await trigger.getAttribute("aria-expanded"),"false");assert.equal(await all.getAttribute("aria-pressed"),"true");
          await trigger.scrollIntoViewIfNeeded();const rootHeight=await root.evaluate(el=>el.getBoundingClientRect().height);
          await trigger.click();await tab.locator("[data-withdraw-filter-disclosure]").waitFor({state:"visible"});
          const paint=await root.evaluate(el=>{const menu=el.querySelector("[data-withdraw-filter-menu]"),frame=menu.getBoundingClientRect(),heading=el.querySelector("h2").getBoundingClientRect(),trigger=el.querySelector("[data-withdraw-filter-trigger]").getBoundingClientRect(),probe=document.createElement("span");probe.style.color="var(--efhc-ct-accent)";probe.style.backgroundColor="color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)";el.append(probe);const css=getComputedStyle(probe),ink=css.color,fill=css.backgroundColor;probe.remove();const rows=[...menu.querySelectorAll("[data-withdraw-filter-option]")].map(n=>{const r=n.getBoundingClientRect(),s=getComputedStyle(n);return {top:Math.round(r.top),inside:r.left>=frame.left-1&&r.right<=frame.right+1,height:r.height,edge:s.borderTopWidth,color:s.color,selected:n.getAttribute("aria-pressed")==="true"}});return {rows,ink,fill,actual:getComputedStyle(menu).backgroundColor,edge:getComputedStyle(menu).borderTopWidth,aligned:Math.abs((heading.top+heading.bottom)/2-(trigger.top+trigger.bottom)/2)<2&&trigger.left>=heading.right,upward:frame.bottom<=trigger.top+1,rightAligned:Math.abs(frame.right-trigger.right)<2,compact:frame.width<=Math.max(...[...menu.querySelectorAll("[data-withdraw-filter-option]")].map(n=>{const range=document.createRange();range.selectNodeContents(n);const s=getComputedStyle(n);return range.getBoundingClientRect().width+parseFloat(s.paddingLeft)+parseFloat(s.paddingRight)}))+4,height:el.getBoundingClientRect().height,overflow:menu.scrollWidth>menu.clientWidth+1};});
          assert.equal(await root.locator('[data-withdraw-filter-option="CANCELED"]').count(),0);assert.equal(paint.rows.length,4);assert.equal(new Set(paint.rows.map(r=>r.top)).size,4);assert.ok(paint.aligned&&paint.upward&&paint.rightAligned&&paint.compact&&!paint.overflow&&Math.abs(paint.height-rootHeight)<1&&paint.rows.every(r=>r.inside&&r.height>=44),JSON.stringify(paint));assert.equal(paint.edge,"1px");assert.equal(paint.actual,paint.fill);assert.deepEqual(paint.rows.map(r=>r.edge),["0px","1px","1px","1px"]);assert.equal(paint.rows.find(r=>r.selected).color,paint.ink);
          await root.locator('[data-withdraw-filter-option="PAID"]').click();await tab.waitForFunction(()=>document.querySelector("[data-withdraw-filter-disclosure]").getBoundingClientRect().height<1);assert.equal(await trigger.getAttribute("aria-expanded"),"false");await trigger.click();assert.equal(await root.locator('[data-withdraw-filter-option="PAID"]').getAttribute("aria-pressed"),"true");await all.click();await tab.waitForFunction(()=>document.querySelector("[data-withdraw-filter-disclosure]").getBoundingClientRect().height<1);
        }
      }finally{await iso.close();}
    }
  });
  await check("Navigation takes Energy card width and reports existing height for every layout",async()=>{
    const catalog=JSON.parse(await readFile(new URL("./source-interface-contract.json",import.meta.url),"utf8"));
    const ids=catalog.REGISTRY.BN.map((id,index)=>({id,slot:index+1,style:catalog.SOURCE_STYLE.BN[id]||id}));
    const isolated=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    const cases=[];
    try{
      await isolated.route("**/*",route=>new URL(route.request().url()).origin===origin?route.continue():route.abort());
      const tab=await isolated.newPage();
      await tab.goto(base,{waitUntil:"load",timeout:25000});
      await tab.locator('.efhc-energy-stage[data-energy-mobile-stage]').waitFor({state:"visible"});
      await tab.locator('.efhc-game-nav[data-nav-width-aligned="true"]').waitFor({state:"visible"});
      for(const width of [320,390,768]){
        await tab.setViewportSize({width,height:844});
        await tab.waitForFunction(()=>{
          const card=document.querySelector(".efhc-energy-stage[data-energy-mobile-stage]").getBoundingClientRect();
          const grid=document.querySelector(".efhc-game-nav_grid").getBoundingClientRect();
          return Math.abs(card.left-grid.left)<=1&&Math.abs(card.right-grid.right)<=1;
        });
        const rows=await tab.evaluate(options=>{
          const nav=document.querySelector(".efhc-game-nav");
          const grid=nav.querySelector(".efhc-game-nav_grid");
          const card=document.querySelector(".efhc-energy-stage[data-energy-mobile-stage]").getBoundingClientRect();
          const original=[grid.dataset.bn,grid.dataset.canonBn];
          const rect=n=>{const r=n.getBoundingClientRect();return {left:r.left,right:r.right,width:r.width,height:r.height};};
          try{
            return options.map(option=>{
              grid.dataset.bn=option.style;grid.dataset.canonBn=option.id;
              nav.removeAttribute("data-nav-width-aligned");
              const previousBody=rect(grid),previousTotal=rect(nav).height;
              nav.dataset.navWidthAligned="true";
              return {width:innerWidth,...option,card:card.toJSON(),previousBody,previousTotal,body:rect(grid),total:rect(nav).height,
                targets:[...grid.querySelectorAll("[data-nav-key]")].map(n=>{const a=rect(n),l=n.querySelector(".efhc-game-nav_label");return {...a,labelFits:l.scrollWidth<=l.clientWidth+1};})};
            });
          }finally{grid.dataset.bn=original[0];grid.dataset.canonBn=original[1];nav.dataset.navWidthAligned="true";}
        },ids);
        cases.push(...rows);
        for(const row of rows){
          assert.ok(Math.abs(row.card.left-row.body.left)<=1 && Math.abs(row.card.right-row.body.right)<=1,JSON.stringify(row));
          assert.equal(row.targets.length,6);
          assert.ok(row.targets.every(x=>x.width>=44&&x.height>=44&&x.labelFits),JSON.stringify(row));
        }
      }
    }finally{
      await writeFile(path.join(artifactDir,"bottom-nav-width-and-heights.json"),JSON.stringify(cases,null,2));
      for(const x of cases)console.log("USER_NAV_DIMENSIONS "+JSON.stringify({slot:x.slot,id:x.id,viewport:x.width,baselineHeight:x.previousBody.height,alignedHeight:x.body.height,alignedWidth:x.body.width,cardWidth:x.card.width}));
      await isolated.close();
    }
    assert.equal(cases.length,ids.length*3);
  });
  await check("The USER canvas, Profile, Settings and languages follow the approved 5% palette tint",async()=>{
    const themes=JSON.parse(await readFile(new URL("../../../frontend/src/design-system/color-theme-registry.json",import.meta.url),"utf8")).themes;
    const results=[];
    for(const theme of themes){
      const ctx=await browser.newContext({viewport:{width:360,height:820},serviceWorkers:"block"});
      try{
        await ctx.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
        const tab=await ctx.newPage();
        await tab.goto(base+"web-profile/",{waitUntil:"domcontentloaded",timeout:25000});
        await tab.evaluate(({key,ct})=>{
          const prefs=JSON.parse(sessionStorage.getItem(key)||"null")||{};
          Object.assign(prefs,{interface_settings_version:4,lang:"ru",color_theme_id:ct,global_theme_id:ct.slice(3)});
          sessionStorage.setItem(key,JSON.stringify(prefs));
        },{key:settingsKey,ct:theme.id});
        await tab.reload({waitUntil:"domcontentloaded",timeout:25000});
        await tab.locator('[data-theme-page-surface="true"][data-color-theme-id="'+theme.id+'"]').first().waitFor({state:"attached"});
        const trigger=tab.locator("#profilePage .source-profile-language-button");
        await trigger.waitFor({state:"visible"});
        const basePaint=await trigger.evaluate((el,accent)=>{
          const css=getComputedStyle(el),shell=getComputedStyle(el.closest(".efhc-independent-shell"));
          const main=getComputedStyle(el.closest("#efhc-main-content"));
          const want=document.createElement("span");
          want.style.setProperty("background-color","color-mix(in srgb,#000000 95%,"+accent+" 5%)","important");
          document.body.append(want);
          const expected=getComputedStyle(want).backgroundColor;
          want.remove();
          return {bg:shell.backgroundColor,gradient:shell.backgroundImage,main:main.backgroundColor,trigger:css.backgroundColor,
            triggerImage:css.backgroundImage,expected};
        },theme.accent);
        await trigger.click();
        const menu=tab.locator("#profilePage .source-profile-language-menu");
        await menu.waitFor({state:"visible"});
        const openPaint=await menu.evaluate(el=>{
          const m=getComputedStyle(el),b=getComputedStyle(el,"::backdrop");return [m.backgroundColor,m.backgroundImage,b.backgroundColor];
        });
        await tab.mouse.click(4,4);
        await menu.waitFor({state:"hidden"});
        await tab.locator('[data-profile-settings-entry="interface-card"]').click();
        const overlay=tab.locator('[data-modal-reference-layout="settings"]');
        const settings=overlay.locator(".efhc-reference-dialog");
        await settings.waitFor({state:"visible"});
        const panel=await settings.evaluate((el,accent)=>{
          const css=getComputedStyle(el);
          const want=document.createElement("span");
          want.style.setProperty("background-color","color-mix(in srgb,#000000 95%,"+accent+" 5%)","important");
          document.body.append(want);
          const expected=getComputedStyle(want).backgroundColor;
          want.remove();
          const r=el.getBoundingClientRect();
          return {color:css.backgroundColor,img:css.backgroundImage,width:r.width,expected};
        },theme.accent);
        if(["CT-03","CT-04"].includes(theme.id)){
          try{await tab.screenshot({path:path.join(artifactDir,"settings-black-canvas-"+theme.id+".png"),animations:"disabled",timeout:4000});}catch(e){console.log("SETTINGS_CANVAS_SCREENSHOT_SKIPPED",theme.id,String(e));}
        }
        results.push({theme:theme.id,basePaint,openPaint,panel});
        if(["CT-03","CT-04"].includes(theme.id)){
          await tab.goto(base+"exchange/",{waitUntil:"domcontentloaded",timeout:25000});
          const outside=tab.locator(".efhc-independent-shell[data-interface-app-mode=user]");
          await outside.waitFor({state:"attached"});
          await tab.waitForFunction(t=>document.documentElement.dataset.colorThemeId===t,theme.id);
          const canvas=await outside.evaluate(el=>{
            const c=getComputedStyle(el);return [c.backgroundColor,c.backgroundImage];
          });
          assert.equal(canvas[0],basePaint.expected,theme.id+" shared canvas outside Profile follows the same palette");
          assert.equal(canvas[1],"none",theme.id+" no canvas gradient");
        }
      }finally{await ctx.close();}
    }
    for(const row of results){
      console.log("USER_PROFILE_UNIFORM_TINT",JSON.stringify(row));
      assert.equal(row.basePaint.bg,row.basePaint.expected,row.theme+" even page tint from the active palette");
      assert.equal(row.basePaint.gradient,"none",row.theme+" no bright spot or canvas gradient on Profile");
      assert.equal(row.basePaint.main,"rgba(0, 0, 0, 0)",row.theme+" page does not paint an extra base");
      assert.deepEqual([row.basePaint.trigger,row.basePaint.triggerImage],[row.basePaint.expected,"none"],row.theme+" the language control uses the neutral backing");
      assert.deepEqual(row.openPaint,[row.basePaint.expected,"none","rgba(0, 0, 0, 0)"],row.theme+" popover uses the same opaque fill without painting the page");
      assert.deepEqual([row.panel.color,row.panel.img],[row.panel.expected,"none"],row.theme+" Settings window colour follows its independent role");
      assert.ok(row.panel.width>0,row.theme+" Settings retains a real visible frame");
    }
    assert.equal(results.length,10);
  });
  await check("Panels elevation and Portfolio square frames share the CT03 shape",()=>verifyPanelsThemeShape({browser,base,settingsKey}));
  await check("USER shell and six-link navigation alternatives fit narrow screens and keep shape across all colors and reload",()=>verifyUserShellShape({browser,base,settingsKey}));
  await check("All lower navigation layouts use the six shared refined icons with an accent only for current route",async()=>{
    const canon=JSON.parse(await readFile(new URL("./source-interface-contract.json",import.meta.url),"utf8"));
    for(const width of [320,390]){
      const iso=await browser.newContext({viewport:{width,height:844},serviceWorkers:"block"});
      try{
        await iso.route("**/*",r=>new URL(r.request().url()).origin===new URL(base).origin?r.continue():r.abort());
        await iso.addInitScript(key=>{
          const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,
            lang:"ru",color_theme_id:"CT-03",music_enabled:false,interface_variants:{}});
          for(const name of [key,"EFHC_DEVICE_VIEW_PREFERENCES"]){
            if(!localStorage.getItem(name))localStorage.setItem(name,prefs);
          }
        },settingsKey);
        const tab=await iso.newPage();
        await tab.goto(base+"exchange/",{waitUntil:"domcontentloaded",timeout:25000});
        const nav=tab.locator(".efhc-game-nav_grid[data-bn='BN-23']");
        await nav.waitFor({state:"visible",timeout:12000});
        const clean=await nav.locator(".efhc-game-nav_icon").evaluateAll(nodes=>nodes.map(node=>{
          const s=getComputedStyle(node);
          return [s.backgroundColor,s.backgroundImage,s.boxShadow];
        }));
        assert.equal(clean.length,6,"new settings start on the clean variant with all six icons");
        for(const [paint,image,shadow] of clean){
          assert.equal(paint,"rgba(0, 0, 0, 0)","persisted clean variant: transparent icon backing");
          assert.match(image,/^none(?:,\s*none)*$/);
          assert.equal(shadow,"none");
        }
        const variants=canon.REGISTRY.BN.map(id=>canon.SOURCE_STYLE.BN[id]||id);
        const data=await nav.evaluate((grid,variants)=>{
          const original=grid.dataset.bn;
          const probe=document.createElement("span");
          probe.style.color="color-mix(in srgb,var(--efhc-ct-accent) 94%,white)";
          grid.append(probe);
          try{
            const accent=getComputedStyle(probe).color;
            return variants.map(id=>{
              grid.dataset.bn=id;
              return Array.from(grid.querySelectorAll(":scope > button[data-nav-key]"),link=>{
                const icon=link.querySelector("svg[data-app-nav-icon]");
                const bounds=icon?.getBoundingClientRect();
                const path=Array.from(icon?.querySelectorAll("path,rect,circle")||[]).find(element=>
                  [element.getAttribute("stroke"),element.getAttribute("fill")].some(value=>value?.startsWith("url(#")));
                const reference=[path?.getAttribute("stroke"),path?.getAttribute("fill")].find(value=>value?.startsWith("url(#"));
                const paint=reference?document.getElementById(reference.slice(5,-1)):null;
                return {
                  kind:icon?.dataset.appNavIcon,
                  finish:icon?.dataset.navIconFinish,
                  active:link.getAttribute("aria-current")==="page",
                  hidden:icon?.getAttribute("aria-hidden"),
                  size:bounds?[bounds.width,bounds.height]:null,
                  hasUniquePaint:!!paint&&icon.contains(paint),
                  rootStroke:icon&&getComputedStyle(icon).stroke,
                  fillOnlyStroke:(() => {
                    const selector={energy:"path:last-child",panels:"path:last-child",tasks:"path[fill-rule=evenodd]",referrals:"g > path",ranks:"path[fill-rule=evenodd]"}[icon?.dataset.appNavIcon];
                    const part=selector&&icon.querySelector(selector);
                    return part?getComputedStyle(part).stroke:null;
                  })(),
                  color:paint&&getComputedStyle(paint.lastElementChild).stopColor,
                  accent,
                };
              });
            });
          }finally{grid.dataset.bn=original;probe.remove();}
        },variants);
        for(const row of data){
          assert.deepEqual(row.map(item=>item.kind),["energy","panels","exchange","tasks","referrals","ranks"]);
          assert.equal(row.filter(item=>item.active).length,1);
          for(const item of row){
            assert.equal(item.finish,"soft-metal");
            assert.equal(item.hidden,"true");
            assert.ok(item.size&&item.size.every(px=>px>=12&&px<=32),JSON.stringify(item));
            assert.ok(item.hasUniquePaint);
            assert.equal(item.rootStroke,"none",item.kind+" inherits no glyph outline");
            if(item.kind!=="exchange") assert.equal(item.fillOnlyStroke,"none",item.kind+" fill-only details stay clear");
            assert.equal(item.color,item.active?item.accent:"rgb(144, 169, 211)");
          }
        }
      }finally{await iso.close();}
    }
  });
  await check("Panels generation metrics keep their labels and put Generation before Total generation in every template",async()=>{
    const canon=JSON.parse(await readFile(new URL("./source-interface-contract.json",import.meta.url),"utf8"));
    const scope=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    try{
      await scope.route("**/*",r=>new URL(r.request().url()).origin===new URL(base).origin?r.continue():r.abort());
      const tab=await scope.newPage();
      await tab.goto(base+"panels/",{waitUntil:"domcontentloaded",timeout:25000});
      for(const pick of canon.REGISTRY.PH){
        await tab.evaluate(({key,pick})=>{
          const saved=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",color_theme_id:"CT-03",interface_variants:{PH:pick},music_enabled:false});
          for(const k of [key,"EFHC_DEVICE_VIEW_PREFERENCES"]){
            localStorage.setItem(k,saved);
            sessionStorage.setItem(k,saved);
          }
        },{key:settingsKey,pick});
        await tab.reload({waitUntil:"domcontentloaded",timeout:25000});
        const physical=canon.SOURCE_STYLE.PH[pick]||pick;
        const summary=tab.locator('.efhc-panels-shell [data-panels-hero-source="panelsHero"][data-ph="'+physical+'"]');
        await summary.waitFor({state:"visible",timeout:12000});
        for(const w of [320,390]){
          await tab.setViewportSize({width:w,height:844});
          const entries=await summary.locator(":is(.panels-stat-label,.efhc-game-stat_label)").allTextContents();
          assert.equal(entries.length,3,physical+" "+w+" metric count");
          assert.deepEqual(entries.slice(1),["Генерация","Общая генерация"],physical+" "+w+" metric ordering");
        }
      }
    }finally{await scope.close();}
  });
  await check("Physical Panels template backings use the active palette, not a template colour",async()=>{
    for(const ct of ["CT-01","CT-10","CT-03","CT-04","CT-05","CT-06","CT-07","CT-08","CT-09","CT-02"]){
      const scope=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
      try{
        await scope.route("**/*",r=>new URL(r.request().url()).origin===new URL(base).origin?r.continue():r.abort());
        const page=await scope.newPage();
        for(const [ph,physical] of [["PH-03","PH-03"],["PH-04","PH-04"],["PH-06","PH-12"]]){
          await page.goto(base+"panels/",{waitUntil:"domcontentloaded",timeout:18000});
          await page.evaluate(({ct,ph,key})=>{
            const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",color_theme_id:ct,global_theme_id:ct.slice(3),interface_variants:{PH:ph,PA:"PA-01"},square_theme_restore:ct==="CT-02"?{}:null,music_enabled:false});
            for(const keyName of [key,"EFHC_DEVICE_VIEW_PREFERENCES"]){
              localStorage.setItem(keyName,prefs);
              sessionStorage.setItem(keyName,prefs);
            }
          },{ct,ph,key:settingsKey});
          await page.reload({waitUntil:"domcontentloaded",timeout:18000});
          await page.waitForFunction(ct=>document.documentElement.dataset.colorThemeId===ct,ct,{timeout:7000});
          const panel=page.locator('#panelsPage .efhc-panels-source-hero[data-ph="'+physical+'"]');
          await panel.waitFor({state:"visible",timeout:9000});
          const fills=await panel.evaluate(node=>{
            const expected=document.createElement("span");
            expected.style.backgroundColor="color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)";
            node.append(expected);
            try{return [getComputedStyle(node).backgroundColor,getComputedStyle(expected).backgroundColor];}
            finally{expected.remove();}
          });
          assert.notEqual(fills[1],"rgba(0, 0, 0, 0)",ct+" active palette is available");
          assert.equal(fills[0],fills[1],ct+"/"+physical+" shared backing role");
        }
      }finally{await scope.close();}
    }
    console.log("USER_PANELS_SOURCE_BACKING_CHROMA_PASS templates=3 palettes=10 cases=30");
  });
  await check("Record localized label fit in Chromium",()=>runLocalizedLabelAudit({browser,base,root,artifactDir}));

  await check("All six Ranks upper cards match the Referrals background in every color",async()=>{
    const canon=JSON.parse(await readFile(new URL("./source-interface-contract.json",import.meta.url),"utf8"));
    const context=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    try{
      await context.route("**/*",route=>new URL(route.request().url()).origin===origin?route.continue():route.abort());
      await context.addInitScript(({key,defaults})=>{
        if(!localStorage.getItem(key))localStorage.setItem(key,JSON.stringify({interface_settings_version:4,lang:"ru",color_theme_id:"CT-01",interface_variants:defaults,music_enabled:false}));
      },{key:settingsKey,defaults:canon.DEFAULTS});
      const tab=await context.newPage(),accentPaint=async node=>node.evaluate(e=>{
        const s=getComputedStyle(e);return [s.backgroundColor,s.backgroundImage];
      });
      await tab.goto(base+"referrals/",{waitUntil:"domcontentloaded",timeout:30000});
      await tab.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:"hidden",timeout:30000});
      await tab.locator(".efhc-interface-customization-button").click();
      const refs=new Map(), color=tab.locator('[data-color-theme-control="true"]');
      for(const ct of ["CT-01","CT-10","CT-03","CT-04","CT-05","CT-06","CT-07","CT-08","CT-09","CT-02"]){
        await tab.waitForFunction(value=>document.documentElement.dataset.colorThemeId===value,ct);
        refs.set(ct,await accentPaint(tab.locator('[data-public-surface="referrals"] > .efhc-game-hero')));
        const want=await tab.evaluate(()=>{const probe=document.createElement("span");probe.style.backgroundColor="color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)";document.body.append(probe);const color=getComputedStyle(probe).backgroundColor;probe.remove();return color;});
        assert.deepEqual(refs.get(ct),[want,"none"],ct+" one active palette backing");
        const strip=await tab.locator('[data-public-surface="referrals"] .efhc-bonus-earnings-strip').evaluate(el=>{
          const paint=getComputedStyle(el);
          const full=getComputedStyle(el.closest(".efhc-game-hero")).backgroundColor;
          const canvas=document.createElement("canvas"),cx=canvas.getContext("2d");
          const channels=ink=>{cx.clearRect(0,0,1,1);cx.fillStyle=ink;cx.fillRect(0,0,1,1);return [...cx.getImageData(0,0,1,1).data].slice(0,3)};
          return {inset:channels(paint.backgroundColor),frame:channels(full),image:paint.backgroundImage};
        });
        assert.equal(strip.image,"none",ct+" Referrals totals have a flat backing");
        assert.deepEqual(strip.inset,strip.frame,ct+" Referrals totals use the same 5% plane");
        await color.click();
      }
      await tab.goto(base+"ranks/",{waitUntil:"domcontentloaded",timeout:30000});
      await tab.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:"hidden",timeout:30000});
      await tab.addStyleTag({content:'[data-ranks-hero-summary]{transition:none!important;animation:none!important}'});
      await tab.locator(".efhc-interface-customization-button").click();
      const selector=tab.locator('[data-interface-variant-group="KG"]').first(),hero=tab.locator('[data-ranks-hero-summary="responsive-ranks-summary"]');
      for(const variant of canon.REGISTRY.KG){
        const physical=canon.RANK_STYLE_ID_BY_SELECTION[canon.SOURCE_STYLE.KG[variant]||variant];
        await tab.waitForFunction(value=>document.querySelector('.efhc-ranks-shell[data-kg]')?.dataset.kg===value,physical);
        for(const ct of ["CT-01","CT-10","CT-03","CT-04","CT-05","CT-06","CT-07","CT-08","CT-09","CT-02"]){
          await tab.waitForFunction(value=>document.documentElement.dataset.colorThemeId===value,ct);
          if(ct==="CT-02"){
            const order=canon.REGISTRY.KG;
            for(let step=0;step<(order.indexOf(variant)-order.indexOf("KG-05")+order.length)%order.length;step++)await selector.press("ArrowRight");
            await tab.waitForFunction(value=>document.querySelector(".efhc-ranks-shell[data-kg]")?.dataset.kg===value,physical);
          }
          assert.deepEqual(await accentPaint(hero),refs.get(ct),physical+"/"+ct);
          if(physical==="KG-10"){
            const border=await hero.evaluate(el=>{
              const head=el.querySelector(".efhc-game-hero_head"), rows=[...el.querySelectorAll(".efhc-game-stat")];
              return [getComputedStyle(head).borderBottomWidth,...rows.map(row=>{
                const paint=getComputedStyle(row);
                return [paint.borderTopWidth,paint.borderBottomWidth,paint.borderLeftWidth];
              })];
            });
            assert.deepEqual(border,["1px",["0px","1px","0px"],["0px","0px","0px"]],ct+" Ranks two divider rows");
          }
          await color.click();
        }
        await selector.press("ArrowRight");
      }
    }finally{await context.close();}
  });

  await check("Retired Tasks and Referrals layouts return to the default; only active groups can be customized",async()=>{
    for(const ct of ["CT-03","CT-10"]){
      const isolated=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
      try {
        await isolated.route("**/*",request=>new URL(request.request().url()).origin===origin?request.continue():request.abort());
        await isolated.addInitScript(({key,ct})=>{
          if(!localStorage.getItem(key)) localStorage.setItem(key,JSON.stringify({interface_settings_version:4,lang:"ru",color_theme_id:ct,interface_variants:{TG:"TG-04",RG:"RG-13"},music_enabled:false}));
        },{key:settingsKey,ct});
        const tab=await isolated.newPage();
        for(const [route,group] of [["tasks/","TG"],["referrals/","RG"]]){
          await tab.goto(base+route,{waitUntil:"domcontentloaded",timeout:30000});
          await tab.waitForFunction(value=>document.documentElement.dataset.colorThemeId===value,ct);
          const groupSelector='[data-interface-variant-group="'+group+'"]';
          const pageLayout=tab.locator(groupSelector).first();
          const physical="data-"+group.toLowerCase();
          await pageLayout.waitFor({state:"visible",timeout:12000});
          assert.equal(await pageLayout.getAttribute(physical),group+"-01",route+" from a retired stored variant");
          assert.equal(await pageLayout.getAttribute("data-interface-variant-readonly"),null);
          await tab.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:"hidden",timeout:30000});
          await tab.locator('.efhc-interface-customization-button').click();
          assert.equal(await pageLayout.getAttribute("data-interface-selection-active"),"true");
          await tab.reload({waitUntil:"domcontentloaded",timeout:30000});
          await pageLayout.waitFor({state:"visible",timeout:12000});
          assert.equal(await pageLayout.getAttribute(physical),group+"-01",route+" remains first after a reload");
        }
      }finally{await isolated.close();}
    }
  });
  await check("OWNER My Panels card positions 1/9 and square preset",async()=>{
    for(const [ct,stored,style,slot] of [["CT-03",undefined,"PC-10",1],["CT-03","PC-01","PC-01",9],["CT-02",undefined,"PC-01",10]]){
      const iso=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
      try{
        await iso.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
        await iso.addInitScript(({key,ct,stored})=>{if(!localStorage.getItem(key)){
          const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",color_theme_id:ct,interface_variants:stored?{PC:stored}:{},music_enabled:false});
          for(const k of [key,"EFHC_DEVICE_VIEW_PREFERENCES"])localStorage.setItem(k,prefs);
        }},{key:settingsKey,ct,stored});
        const tab=await iso.newPage();await tab.goto(base+"panels/portfolio/",{waitUntil:"domcontentloaded",timeout:25000});
        const surface=tab.locator('[data-interface-variant-group="PC"][data-pc]');
        await surface.waitFor({state:"visible"});
        await tab.waitForFunction(value=>document.querySelector('[data-interface-variant-group="PC"][data-pc]')?.dataset.pc===value,style);
        await tab.locator(".efhc-entry-splash[aria-hidden=false]").waitFor({state:"hidden"});
        const edit=tab.locator(".efhc-interface-customization-button");await edit.click();
        assert.match(await surface.getAttribute("aria-label"),new RegExp("Шаблон: "+slot+" из 10"));
        if(ct==="CT-02"){
          assert.equal(await tab.evaluate(()=>document.documentElement.dataset.userSquarePage),"true","square preset still selected by stable CT-02");
          assert.equal(await surface.evaluate(n=>getComputedStyle(n).borderTopLeftRadius),"0px");
        }
        if(slot===1){
          await surface.press("ArrowLeft");assert.match(await surface.getAttribute("aria-label"),/Шаблон: 10 из 10/);
          await surface.press("ArrowLeft");assert.match(await surface.getAttribute("aria-label"),/Шаблон: 9 из 10/);
          assert.equal(await surface.getAttribute("data-pc"),"PC-01","former first model is now ninth");
        }
        await edit.click();
      }finally{await iso.close();}
    }
  });
  await check("OWNER Panels 7 spacing and activation 1/5 order",async()=>{
    for(const ct of ["CT-03","CT-02"]){
      const iso=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
      try{
        await iso.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
        await iso.addInitScript(({key,ct})=>{if(!localStorage.getItem(key)){
          const saved=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",color_theme_id:ct,interface_variants:{PH:"PH-07"},square_theme_restore:ct==="CT-02"?{}:null,music_enabled:false});
          for(const k of [key,"EFHC_DEVICE_VIEW_PREFERENCES"])localStorage.setItem(k,saved);
        }},{key:settingsKey,ct});
        const tab=await iso.newPage();
        await tab.goto(base+"panels/",{waitUntil:"domcontentloaded",timeout:25000});
        const hero=tab.locator('[data-ph="PH-21"][data-hero-row-layout="flat"]');
        const activation=tab.locator('[data-panels-activation-source="panels-activation-card"]');
        await hero.waitFor({state:"visible"});await activation.waitFor({state:"visible"});
        assert.equal(await activation.getAttribute("data-pa"),"PA-11","new default is old activation 5");
        for(const width of [320,390]){
          await tab.setViewportSize({width,height:844});
          const g=await hero.evaluate(node=>{
            const content=node.querySelector(".efhc-game-hero_content"),head=node.querySelector(".efhc-game-hero_head"),body=node.querySelector(".efhc-game-hero_body"),rows=[...node.querySelectorAll(".efhc-game-stat")];
            const r=node.getBoundingClientRect(),h=head.getBoundingClientRect(),rr=rows.map(el=>el.getBoundingClientRect()),s=getComputedStyle(content);
            return {left:rr[0].left-r.left,right:r.right-rr[0].right,bottom:r.bottom-rr[2].bottom,first:rr[0].bottom-h.bottom,second:rr[1].bottom-rr[0].bottom,bodyGap:getComputedStyle(body).marginTop,lastPadding:getComputedStyle(rows[2]).paddingBottom,paddingBottom:s.paddingBottom,fit:node.scrollWidth<=node.clientWidth+1};
          });
          assert.ok(g.fit&&Math.abs(g.first-g.second)<=1&&Math.abs(g.bottom-g.left)<=1&&Math.abs(g.left-g.right)<=1,JSON.stringify({ct,width,g}));
          assert.equal(g.bodyGap,"0px");assert.equal(g.lastPadding,"0px");
        }
        await tab.locator(".efhc-entry-splash[aria-hidden=false]").waitFor({state:"hidden"});
        const edit=tab.locator(".efhc-interface-customization-button");await edit.click();
        const selected=tab.locator('[data-interface-variant-group="PA"]');
        for(const style of ["PA-02","PA-04","PA-10","PA-01","PA-12","PA-11"]){
          await selected.press("ArrowRight");await tab.waitForFunction(value=>document.querySelector('[data-panels-activation-source="panels-activation-card"]').dataset.pa===value,style);
        }
        await edit.click();
        await tab.evaluate(key=>{
          for(const k of [key,"EFHC_DEVICE_VIEW_PREFERENCES"]){
            const prefs=JSON.parse(localStorage.getItem(k));prefs.interface_variants.PA="PA-01";localStorage.setItem(k,JSON.stringify(prefs));sessionStorage.setItem(k,JSON.stringify(prefs));
          }
        },settingsKey);
        await tab.reload({waitUntil:"domcontentloaded"});
        await tab.waitForFunction(()=>document.querySelector('[data-panels-activation-source="panels-activation-card"]')?.dataset.pa==="PA-01");
      }finally{await iso.close();}
    }
  });
  await check("Four OWNER row headers keep real metrics and canonical divider shapes",async()=>{
    const palette=JSON.parse(await readFile(new URL("./source-interface-contract.json",import.meta.url),"utf8")).COLOR_THEME_CATALOG;
    for(const ct of palette.map(x=>x.id)){
      const iso=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
      try{
        await iso.route("**/*",r=>new URL(r.request().url()).origin===new URL(base).origin?r.continue():r.abort());
        const tab=await iso.newPage();
        for(const [route,group,selection,style,layout,count] of [["panels/","PH","PH-07","PH-21","flat",3],["panels/","PH","PH-08","PH-22","framed",3],["tasks/","TG","TG-02","TG-21","flat",2],["tasks/","TG","TG-03","TG-22","framed",2]]){
          await tab.goto(base+route,{waitUntil:"domcontentloaded",timeout:25000});
          await tab.evaluate(({key,ct,group,selection})=>{
            const saved=JSON.stringify({interface_settings_version:4,lang:"ru",color_theme_id:ct,interface_variants:{[group]:selection},square_theme_restore:ct==="CT-02"?{}:null,music_enabled:false});
            for(const k of [key,"EFHC_DEVICE_VIEW_PREFERENCES"]){localStorage.setItem(k,saved);sessionStorage.setItem(k,saved)}
          },{key:settingsKey,ct,group,selection});
          await tab.reload({waitUntil:"domcontentloaded",timeout:25000});
          const hero=tab.locator('[data-interface-variant-group="'+group+'"][data-'+group.toLowerCase()+'="'+style+'"][data-hero-row-layout="'+layout+'"]');
          await hero.waitFor({state:"visible",timeout:12000});
          for(const width of [320,390]){
            await tab.setViewportSize({width,height:844});
            const result=await hero.evaluate((node,layout)=>{
              const list=node.querySelector(".efhc-game-stats,.efhc-bonus-earnings-strip"),rows=[...list.querySelectorAll(".efhc-game-stat,.efhc-bonus-earnings-row")];
              const rect=node.getBoundingClientRect(),border=getComputedStyle(list),head=getComputedStyle(node.querySelector(".efhc-game-hero_head"));
              return {count:rows.length,width:rect.width,outer:node.scrollWidth<=node.clientWidth+1,headLine:head.borderBottomWidth,listLine:border.borderTopWidth,dividers:rows.map(r=>getComputedStyle(r).borderBottomWidth),inside:rows.every(r=>r.getBoundingClientRect().left>=rect.left-.5&&r.getBoundingClientRect().right<=rect.right+.5)};
            },layout);
            assert.equal(result.count,count);assert.ok(result.outer&&result.inside,JSON.stringify(result));
            assert.equal(result.listLine,layout==="framed"?"1px":"0px");if(layout==="flat")assert.equal(result.headLine,"1px");
            assert.deepEqual(result.dividers,Array.from({length:count},(_,i)=>i<count-1?"1px":"0px"));
          }
        }
      }finally{await iso.close();}
    }
  });
  await check("Previously divergent controls keep the CT03 material in every color",()=>verifyFoundThemeControls({browser,base,settingsKey}));
  await check("Audited USER backings use the neutral foundation and active palette across ten colors",()=>verifySharedUserBackings({browser,base,settingsKey}));
  await check("HUB and non-glowing Activ/VIP follow the canon across ten colors and six Headers",()=>verifyOrdinaryHubAcrossThemes(browser,base,settingsKey));
  await check('real Exchange and Withdraw MAX actions share the canonical geometry and stay enabled',async()=>{
    const isolated=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    const page=await isolated.newPage();
    try{
      for(const width of [320,390]) {
      await page.setViewportSize({width,height:844});
      const values=[];
      for(const route of ['exchange/','withdraw/']){
        await page.goto(base+route,{waitUntil:"domcontentloaded",timeout:30000});
        const max=page.locator('[data-efhc-canon-max="true"]');
        await max.waitFor({state:'visible'});
        assert.equal(await max.isEnabled(),true,route+' MAX is an input shortcut');
        values.push(await max.evaluate(el=>{
          const s=getComputedStyle(el),r=el.getBoundingClientRect();
          return {width:r.width,height:r.height,radius:s.borderTopLeftRadius,line:s.borderTopWidth,
            background:s.backgroundColor,font:s.fontSize,expected:(()=>{const probe=document.createElement("span");probe.style.backgroundColor="color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)";el.append(probe);const paint=getComputedStyle(probe).backgroundColor;probe.remove();return paint})()};
        }));
        const submit=page.locator(route==='exchange/'?'[data-exchange-submit-action="true"]':'[data-withdraw-action="create"]');
        assert.equal(await submit.isDisabled(),true,route+' guest submission remains blocked');
      }
      assert.deepEqual(values[0],values[1],JSON.stringify({width,values}));
      assert.equal(values[0].line,'1px');
      assert.equal(values[0].background,values[0].expected);
      }
    } finally { await isolated.close(); }
  });

  await check('mobile Exchange keeps the amount label unpainted and all actions reachable',async()=>{
    const isolated=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    await isolated.addInitScript(key=>{const prefs=JSON.stringify({interface_settings_version:4,lang:"ru",color_theme_id:"CT-03",music_enabled:false});for(const k of [key,"EFHC_DEVICE_VIEW_PREFERENCES"])localStorage.setItem(k,prefs);},settingsKey);
    const page=await isolated.newPage();
    await page.goto(base+"exchange/",{waitUntil:"domcontentloaded",timeout:30000});
    try {
      for(const width of [320,390]) {
        await page.setViewportSize({width,height:844});
        const panel=page.locator('.efhc-exchange-shell[data-exchange-route-contract]');
        await panel.waitFor({state:'visible'});
        const geometry=await panel.evaluate(shell=>{
          const label=shell.querySelector('.efhc-exchange-input-group');
          const main=shell.closest('.efhc-game-shell_main');
          const button=shell.querySelector('[data-exchange-withdraw-entrypoint]');
          const controls=[...shell.querySelectorAll('[data-exchange-amount-input],[data-exchange-submit-action],[data-exchange-withdraw-entrypoint]')];
          const rect=shell.getBoundingClientRect(), labelStyle=getComputedStyle(label);
          return {
            background:labelStyle.backgroundColor,image:labelStyle.backgroundImage,shadow:labelStyle.boxShadow,
            allInBounds:controls.length===3&&controls.every(el=>{
              const r=el.getBoundingClientRect();
              return r.width>0&&r.left>=rect.left-1&&r.right<=rect.right+1;
            }),
            needed:Math.round(button.getBoundingClientRect().bottom-rect.top),
            available:main.clientHeight,
            overflow:getComputedStyle(main).overflowY,
          };
        });
        assert.deepEqual([geometry.background,geometry.image,geometry.shadow],['rgba(0, 0, 0, 0)','none','none']);
        assert.ok(geometry.allInBounds,JSON.stringify({width,...geometry}));
        assert.notEqual(geometry.overflow,'clip','Short screens retain a reachable page');
        assert.ok(geometry.needed<=geometry.available+2,JSON.stringify({width,...geometry}));
      }
      const input=page.locator('[data-exchange-amount-input]');
      const submit=page.locator('[data-exchange-submit-action]');
      await input.waitFor({state:'visible'});
      assert.equal(await input.getAttribute("aria-label"),"Введите количество kWh");
      assert.equal(await page.locator("[data-exchange-preview]").count(),0,"Removed receive summary must stay absent");
      assert.equal(await page.getByText("Введите количество kWh. Обратный обмен EFHCm → kWh отсутствует.",{exact:true}).count(),0);
      const displayedWarnings=page.locator('[data-exchange-limit-visible="true"],[data-exchange-amount-helper="true"]');
      for(const [value,invalid] of [['',false],['0',false],['1.',true]]){
        await input.fill(value);
        await input.press('Tab');
        assert.equal(await displayedWarnings.count(),0,'The removed format notice must stay absent: '+value);
        assert.equal(await input.getAttribute('aria-invalid'),String(invalid));
        assert.ok(await submit.isDisabled(),'Unusable amount must not unlock Exchange: '+value);
      }
    } finally { await isolated.close(); }
  });

  isolatedReviewStage = false;
  await check("Serwist installs critical shell then resumes every required offline page in background", async () => {
    await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
    const config = await (await page.request.get(base+"pwa-build.json")).json();
    assert.equal(config.static_export,true);
    assert.ok(config.precache.length > 40,"real export required");
    assert.ok(config.precache_critical.length > 4,"Serwist critical shell missing");
    assert.ok(config.precache_deferred.length > 0,"deferred export missing");
    await page.evaluate(() => Promise.race([
      navigator.serviceWorker.ready.then(() => true),
      new Promise((_,reject) => setTimeout(() => reject(Error("Serwist install timeout")),95000)),
    ]));
    await page.waitForFunction(() => Boolean(navigator.serviceWorker.controller),null,{timeout:15000});
    const criticalState = await page.evaluate(async () => {
      const cfg = await (await fetch("./pwa-build.json",{cache:"no-store"})).json();
      const keys = await caches.keys();
      const paths = new Set();
      for (const name of keys) {
        for (const req of await (await caches.open(name)).keys())
          paths.add(new URL(req.url).pathname);
      }
      return {keys,missing:cfg.precache_critical.filter(url=>!paths.has(url))};
    });
    assert.deepEqual(criticalState.missing,[],"Serwist must atomically cache critical shell before activation");
    assert.ok(criticalState.keys.some(name=>name.includes("precache")),
      "Serwist precache container missing");
    const requiredRouteAssets = config.precache.filter(url =>
      /\.(?:html|js|css)$/.test(url));
    assert.deepEqual(requiredRouteAssets.filter(url =>
      !config.precache_critical.includes(url)),[],
      "Route HTML, JS, and CSS must be installed before the new SW activates");
    // Ensure Energy is hydrated before making the old release's backend
    // unavailable. Offline route testing must not race initial React mount.
    await page.locator('[data-nav-key="nav.panels"]').waitFor({
      state:"visible",timeout:20000,
    });
    // Simulate a previous release's hashed files disappearing from Pages
    // before any optional background prefetch has completed.
    await context.setOffline(true);
    try {
      await page.locator('[data-nav-key="nav.panels"]').click();
      await page.getByRole("heading",{name:"Panels"}).waitFor({
        state:"visible",timeout:15000,
      });
      assert.equal(await page.locator(".efhc-entry-splash").count(),0,
        "An offline Energy-to-Panels transition must not strand the 8% splash");
      await page.locator('[data-nav-key="nav.exchange"]').click();
      await page.getByRole("heading",{name:"Exchange"}).waitFor({
        state:"visible",timeout:15000,
      });
      assert.equal(await page.locator(".efhc-entry-splash").count(),0,
        "An offline Panels-to-Exchange transition must retain React");
      console.log("PWA_SERWIST_CRITICAL_ROUTE_NAV_PASS",JSON.stringify({
        routeAssets:requiredRouteAssets.length,online:false,
      }));
    } finally {
      await context.setOffline(false);
      await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
    }
    // No EFHC PREFETCH_PRIORITY/CACHE_COMPLETE controller remains. Ask the
    // *real* Serwist native CACHE_URLS handler to populate the public export,
    // then verify materialized CacheStorage entries rather than trusting a
    // synthetic completion event or disabling the offline safety assertion.
    const requested=await page.evaluate(async () => {
      const config=await (await fetch("./pwa-build.json",{cache:"no-store"})).json();
      const deferred=config.precache_deferred.filter(url=>
        !url.endsWith(".mp3") &&
        !/\/(?:locale|faq)\/(?!en\.json$)[^/]+\.json$/.test(url));
      const controller=navigator.serviceWorker.controller;
      if (!controller)throw Error("Serwist controller required before native prefetch");
      controller.postMessage({type:"CACHE_URLS",payload:{urlsToCache:deferred}});
      return deferred;
    });
    await page.waitForFunction(async requested=>{
      const cached=new Set();
      for(const name of await caches.keys())
        for(const req of await (await caches.open(name)).keys())
          cached.add(new URL(req.url).pathname);
      return requested.every(url=>cached.has(url));
    },requested,{timeout:95000,polling:500});
    const info = await page.evaluate(async () => {
      const reg = await navigator.serviceWorker.getRegistration();
      const cfg = await (await fetch("./pwa-build.json",{cache:"no-store"})).json();
      const cached = new Set();
      for (const name of await caches.keys()) {
        for (const req of await (await caches.open(name)).keys()) cached.add(new URL(req.url).pathname);
      }
      const required = cfg.precache.filter(url=>!url.endsWith(".mp3") &&
        !/\/(?:locale|faq)\/(?!en\.json$)[^/]+\.json$/.test(url));
      return {registered:Boolean(reg?.active),scope:reg?.scope,cachedCount:cached.size,
        missing:required.filter(url=>!cached.has(url)),cachedPaths:[...cached]};
    });
    assert.equal(info.registered,true);
    assert.equal(info.scope,base);
    assert.deepEqual(info.missing,[],"all application pages and non-on-demand resources must be available offline");
    for (const route of ["/panels/portfolio/index.html","/admin/index.html","/shop/index.html"]) {
      assert.ok(info.cachedPaths.some(path=>path.endsWith(route)),"Offline page missing: "+route);
    }
    assert.ok(info.cachedPaths.some(path=>path.includes("/_next/static/")));
    assert.ok(info.cachedPaths.every(path=>!path.includes("/api/")&&!path.includes("runtime-config.json")),
      "never cache API/private credentials");
    results.push({name:"serwist_offline_inventory",status:"INFO",count:info.cachedCount});
  });
  await check("Cache click independently requests an update and foreground signals coalesce safely", async () => {
    const isolated=await browser.newContext({serviceWorkers:"allow",viewport:{width:390,height:844}});
    await isolated.route("**/*",route=>new URL(route.request().url()).origin===origin
      ? route.continue() : route.abort());
    const profile=await isolated.newPage();
    await profile.addInitScript(() => {
      const expected=new URL("/efhc/",location.origin).href;
      const state={calls:0,offset:0,activated:null,clearMode:"failed"};
      window.__efhcDiscoveryProof=state;
      const originalNow=Date.now;
      Date.now=()=>originalNow()+state.offset;
      const originalUpdate=ServiceWorkerRegistration.prototype.update;
      ServiceWorkerRegistration.prototype.update=function() {
        if(this.scope!==expected)return originalUpdate.call(this);
        state.calls++;
        return navigator.onLine ? Promise.resolve(this) : Promise.reject(new Error("synthetic offline"));
      };
      const originalPost=ServiceWorker.prototype.postMessage;
      ServiceWorker.prototype.postMessage=function(message,transfer) {
        if(message?.type!=="EFHC_PWA_FULL_RESET"||!transfer?.[0])
          return originalPost.call(this,message,transfer);
        if(state.clearMode==="pending"){state.clearReply=transfer[0];return;}
        transfer[0].postMessage({status:state.clearMode});
      };
      window.Telegram={WebApp:{
        isVersionAtLeast:()=>true,
        onEvent:(name,handler)=>{if(name==="activated")state.activated=handler;},
        offEvent:(name,handler)=>{if(name==="activated"&&state.activated===handler)state.activated=null;},
      }};
    });
    try {
      await profile.goto(base+"web-profile/",{waitUntil:"domcontentloaded",timeout:30000});
      await profile.waitForFunction(()=>navigator.serviceWorker.controller&&window.__efhcDiscoveryProof.calls>=1&&window.__efhcDiscoveryProof.activated);
      await profile.locator('[data-profile-settings-entry="interface-card"]').click();
      const maintenance=profile.locator('[data-profile-settings-maintenance="visible"]');
      const button=maintenance.locator('[data-pwa-clear-public-cache="true"]');
      const calls=()=>profile.evaluate(()=>window.__efhcDiscoveryProof.calls);
      const incremented=count=>profile.waitForFunction(n=>window.__efhcDiscoveryProof.calls===n+1,count);
      for(const outcome of ["failed","missing-controller","registering"]) {
        await profile.evaluate(kind=>{
          const proof=window.__efhcDiscoveryProof;
          const sw=navigator.serviceWorker;
          delete sw.controller; delete sw.getRegistration;
          proof.clearMode="failed";
          if(kind==="missing-controller") Object.defineProperty(sw,"controller",{configurable:true,get:()=>null});
          if(kind==="registering") Object.defineProperty(sw,"getRegistration",{configurable:true,value:async()=>undefined});
        },outcome);
        await button.click();
        const expected=outcome==="missing-controller" ? "unavailable" : "failed";
        const status=maintenance.locator(`[role="status"][data-pwa-reset-outcome="${expected}"][data-user-feedback-kind="error"]`);
        await status.waitFor({state:"visible"});
        assert.ok((await status.textContent()).trim(),"Reset failure must render feedback");
        assert.equal(await button.isEnabled(),true);
      }
      await profile.evaluate(()=>{
        const sw=navigator.serviceWorker;delete sw.controller;delete sw.getRegistration;
      });
      for (const reason of ["busy","installing","release-check"]) {
        await profile.evaluate(value=>{window.__efhcDiscoveryProof.clearMode=value;},reason);
        await button.click();
        const status=maintenance.locator('[role="status"][data-pwa-reset-outcome="failed"]');
        await status.waitFor({state:"visible"});
        const feedback=(await status.textContent()).trim();
        assert.ok(feedback,"Known refusal must show user-facing instructions");
        assert.doesNotMatch(feedback,/CACHE-\d|EFHC_RESET|pwa\.clear_public/);
      }
      await profile.evaluate(()=>{window.__efhcDiscoveryProof.clearMode="pending";});
      await button.click();
      await profile.waitForFunction(()=>Boolean(window.__efhcDiscoveryProof.clearReply));
      const reportsSafe=()=>profile.evaluate(()=>new Promise((resolve,reject)=>{
        const channel=new MessageChannel();
        const timeout=setTimeout(()=>reject(new Error("Missing page safety reply")),3000);
        channel.port1.onmessage=event=>{
          clearTimeout(timeout);channel.port1.close();resolve(event.data?.safe);
        };
        navigator.serviceWorker.dispatchEvent(new MessageEvent("message",{
          data:{type:"EFHC_PWA_CLIENT_SAFE",purpose:"upgrade"},ports:[channel.port2],
        }));
      }));
      await profile.evaluate(()=>{window.__efhcDiscoveryProof.offset+=7000;});
      assert.equal(await reportsSafe(),false,"Activation must not overtake a pending full reset");
      await profile.evaluate(()=>{
        const proof=window.__efhcDiscoveryProof;
        proof.clearReply.postMessage({status:"failed"});
        proof.clearReply.close();
      });
      await maintenance.locator('[role="status"][data-pwa-reset-outcome="failed"][data-user-feedback-kind="error"]').waitFor({state:"visible"});
      assert.equal(await reportsSafe(),true,"A failed reset releases its hold");
      // Test every public platform signal separately and a burst together.
      for(const event of ["focus","resume","activated","burst"]) {
        const before=await calls();
        await profile.evaluate(name=>{
          const proof=window.__efhcDiscoveryProof;
          proof.offset+=21000;
          if(name==="focus"||name==="burst")window.dispatchEvent(new Event("focus"));
          if(name==="resume"||name==="burst")document.dispatchEvent(new Event("resume"));
          if(name==="activated"||name==="burst")proof.activated?.();
        },event);
        await incremented(before);
        assert.equal(await calls(),before+1);
      }
      const withinCooldown=await calls();
      await profile.evaluate(() => {
        window.__efhcDiscoveryProof.offset+=19_200;
        document.dispatchEvent(new Event("resume"));
        document.dispatchEvent(new Event("resume"));
      });
      assert.equal(await calls(),withinCooldown,"A burst within the interval is not sent immediately");
      await incremented(withinCooldown);
      console.log("PWA_FOREGROUND_AND_EXPLICIT_DISCOVERY_PASS");
    } finally {await isolated.close();}
  });
  await check("rendered public CSS links use content-addressed paths for every root stylesheet", async () => {
    await page.locator("#__next").waitFor({state:"attached"});
    const links = await page.evaluate(() => [...document.querySelectorAll("link[rel='stylesheet'][href]")]
      .map(link => new URL(link.href).pathname)
      .filter(name => name.startsWith("/efhc/") &&
        !name.includes("/_next/") && name.endsWith(".css")));
    assert.ok(links.length > 0, "Expected public visual stylesheet links");
    for (const link of links) {
      assert.match(link,/\.[a-f0-9]{16}\.css$/,"Public CSS is not release-specific: "+link);
      assert.ok(exportConfig.precache.includes(link),"Hashed public stylesheet missing from cache: "+link);
    }
  });
  await check("fresh browser tab restores device visual choices offline without an owner hint", async () => {
    // This uses only non-sensitive display preferences: no authenticated
    // account, financial payload, operator credential or fake Global ID.
    const previous = await page.evaluate(() => {
      const key = "EFHC_DEVICE_VIEW_PREFERENCES";
      const old = localStorage.getItem(key);
      localStorage.setItem(key, JSON.stringify({
        interface_settings_version:4,lang:"ru",color_theme_id:"CT-03",
        global_theme_id:"03",theme_mode:"dark",music_enabled:false,
      }));
      return old;
    });
    const second = await context.newPage();
    second.setDefaultTimeout(12000);
    try {
      await context.setOffline(true);
      await second.goto(base,{waitUntil:"domcontentloaded",timeout:25000});
      await second.locator('[data-theme-page-surface="true"][data-color-theme-id="CT-03"]')
        .first().waitFor({state:"attached",timeout:12000});
      const state = await second.evaluate(() => ({
        lang:document.documentElement.lang,
        color:document.querySelector('[data-theme-page-surface="true"]')?.getAttribute("data-color-theme-id"),
        leakedOwner:sessionStorage.getItem("efhc:resolved-display-owner"),
        shell:document.querySelector("#__next")?.innerHTML.length || 0,
      }));
      assert.equal(state.lang,"ru");
      assert.equal(state.color,"CT-03");
      assert.equal(state.leakedOwner,null,"a new browser tab must not inherit a validated owner");
      assert.ok(state.shell>100,"real React shell must not await backend bootstrap");
    } finally {
      await context.setOffline(false);
      await second.close();
      await page.evaluate(previous => {
        if(previous===null)localStorage.removeItem("EFHC_DEVICE_VIEW_PREFERENCES");
        else localStorage.setItem("EFHC_DEVICE_VIEW_PREFERENCES",previous);
      },previous).catch(()=>undefined);
    }
  });
  await check("verified same-tab owner restores last read-only snapshot offline on reload", async () => {
    // The same-tab owner marker permits cached display only; it is not auth.
    // Seed production-shaped synthetic snapshots, never a real user's data.
    const owner = "0000000042";
    const foreignOwner = "8000099943";
    const expected = "204.00000000";
    // Reuse the production identifiers rather than introducing another
    // version-labelled storage namespace into this test.
    const demoSessionSource=await readFile(new URL("../../../frontend/src/demo/session.ts",import.meta.url),"utf8");
    const demoScopeKey=demoSessionSource.match(/\bexport const DEMO_SCOPE_KEY\s*=\s*["']([^"']+)["']/)?.[1];
    const guestResumeKey=demoSessionSource.match(/\bconst GUEST_RESUME_KEY\s*=\s*["']([^"']+)["']/)?.[1];
    assert.ok(demoScopeKey&&guestResumeKey,"Demo session storage identifiers must come from production");
    const saved = await page.evaluate(({owner,foreignOwner,cacheKey,authKey,demoScopeKey,guestResumeKey}) => {
      const ownerKey = "efhc:resolved-display-owner";
      const entries = [ownerKey,cacheKey,authKey,demoScopeKey];
      const previous = Object.fromEntries(entries.map(key => [key,sessionStorage.getItem(key)]));
      const durableKey = cacheKey + ":" + owner;
      const oldDurable = localStorage.getItem(durableKey);
      const foreignDurableKey=cacheKey+':'+foreignOwner;
      const oldForeignDurable=localStorage.getItem(foreignDurableKey);
      const oldGuestResume=localStorage.getItem(guestResumeKey);
      const now = Date.now(), stamp = new Date(now).toISOString();
      const expires = new Date(now+86400000).toISOString();
      const snapshot = {
        profile:{
          global_id:owner,username:"Offline Owner",is_vip:false,has_activ:true,
          main_balance:"200.00000000",bonus_balance:"4.00000000",
          available_kwh:"12.00000000",total_generated_kwh:"6.00000000",
          gen_per_sec_base:"0.00000692",gen_per_sec_vip:"0.00000741",
        },
        panels:{active_count:2,total_generated_by_panels:"6.00000000",nearest_expire_at:expires},
        exchange_preview:{ok:true,available_kwh:"12.00000000",
          max_exchangeable_kwh:"12.00000000",rate_kwh_to_efhc:"1.00000000",detail:""},
        meta:{server_now_iso:stamp,gen_per_sec_effective:"0.00001384",
          next_scheduler_eta_sec:0,fallback_task_id:null},
      };
      const panel=(id,public_id,generated_kwh,is_active)=>({
        id,public_id,generated_kwh,is_active,base_gen_per_sec:"0.00000692",
        activated_at:new Date(now-86400000).toISOString(),
        expires_at:is_active?expires:stamp,remaining_seconds:is_active?86400:0,
      });
      const active={items:[
        panel("731","PNL-00990731","1.23456789",true),
        panel("732","PNL-00990732","2.34567890",true),
      ],next_cursor:null,server_now_utc:stamp};
      const archive={items:[panel("733","PNL-00990733","2.41975321",false)],
        next_cursor:null,server_now_utc:stamp};
      const updatedAt=now-16*60000; // read due at next page entry, never expired merely by age
      sessionStorage.setItem(ownerKey,JSON.stringify({global_id:owner,principal:"browser"}));
      sessionStorage.setItem(cacheKey,JSON.stringify({owner,entries:[]}));
      localStorage.setItem(durableKey,JSON.stringify({owner,entries:[
        {key:["syncSnapshot",owner],data:snapshot,updatedAt},
        {key:["exchangePreview",owner],data:snapshot.exchange_preview,updatedAt},
        {key:["panels",owner,"summary"],data:snapshot.panels,updatedAt},
        {key:["panels",owner,"list","active","oldest"],data:{pages:[active],pageParams:[null]},updatedAt},
        {key:["panels",owner,"list","archive","oldest"],data:{pages:[archive],pageParams:[null]},updatedAt},
      ]}));
      return {previous,oldDurable,durableKey,foreignDurableKey,oldForeignDurable,oldGuestResume,guestResumeKey,snapshot,active,archive};
    },{owner,foreignOwner,cacheKey:ownerCacheKey,authKey:authSessionKey,demoScopeKey,guestResumeKey});
    const apiReads=[],unexpectedWrites=[];
    let fixtureInstalled=false,foreignPhase=false,foreignSessionReads=0;
    const foreignCredential='synthetic-owner-switch-'+('a'.repeat(40));
    const apiPattern="**/api/**";
    const routeReadFixture=async route=>{
      const req=route.request(), url=new URL(req.url()), method=req.method();
      const headers={"access-control-allow-origin":origin,"access-control-allow-credentials":"true",
        "access-control-allow-methods":"GET, POST, OPTIONS",
        "access-control-allow-headers":"Authorization, Content-Type, X-EFHC-Test-CSRF, X-Request-ID, Idempotency-Key"};
      if(method==="OPTIONS")return route.fulfill({status:204,headers});
      const routeName=url.pathname;
      // The foreign transition uses the real guest/auth-session application
      // flow on synthetic responses. No display-owner marker is fabricated.
      if(foreignPhase&&method==='POST'&&routeName==='/api/staging/guest')
        return route.fulfill({status:200,contentType:'application/json',headers,body:JSON.stringify({
          ok:true,global_id:foreignOwner,csrf:'synthetic-csrf',mode:'neon-test',scope:'guest',
          demo_bearer_token:foreignCredential,expires_at_epoch:Math.floor(Date.now()/1000)+900,
          guest_resume_token:'synthetic-resume-'+('b'.repeat(32)),
        })});
      if(foreignPhase&&method==='GET'&&routeName==='/api/auth/session'){
        const authorization=req.headers().authorization;
        if(!authorization)return route.fulfill({status:503,contentType:'application/json',headers,body:JSON.stringify({detail:'ISOLATED_AUTH_REQUIRED'})});
        assert.equal(authorization,'Bearer '+foreignCredential,'Foreign session must be proved by the issued local fixture credential');
        foreignSessionReads++;
        return route.fulfill({status:200,contentType:'application/json',headers,body:JSON.stringify({global_id:foreignOwner,provider:'guest',roles:[]})});
      }
      // This is the real read transport against a local response fixture,
      // even sync/me is a read contract despite using POST. No authentication
      // grant is supplied, all commands and other network writes are denied.
      const freshStamp=new Date().toISOString();
      const fresh={
        ...saved.snapshot,
        profile:{...saved.snapshot.profile,total_generated_kwh:"19.00000000",available_kwh:"14.00000000"},
        panels:{...saved.snapshot.panels,active_count:3,total_generated_by_panels:"19.00000000"},
        exchange_preview:{...saved.snapshot.exchange_preview,available_kwh:"14.00000000",max_exchangeable_kwh:"14.00000000"},
        meta:{...saved.snapshot.meta,server_now_iso:freshStamp,gen_per_sec_effective:"0.00002076"},
      };
      let body=null;
      if(method==="POST"&&routeName==="/api/sync/me")body=fresh;
      if(method==="GET"&&routeName==="/api/exchange/preview")body=fresh.exchange_preview;
      if(method==="GET"&&routeName==="/api/user/me/panels-summary")body=fresh.panels;
      if(method==="GET"&&routeName==="/api/panels/active")body={
        ...saved.active,server_now_utc:freshStamp,items:[...saved.active.items,
          {...saved.active.items[0],id:"734",public_id:"PNL-00990734",generated_kwh:"3.00000000"}],
      };
      if(method==="GET"&&routeName==="/api/panels/archive")body=saved.archive;
      if(body!==null&&!foreignPhase) {
        apiReads.push(method+" "+routeName);
        return route.fulfill({status:200,contentType:"application/json",headers,body:JSON.stringify(body)});
      }
      // Guest lease/login attempts are transport bootstrap, not finance;
      // explicitly refuse them instead of letting the test reach a server.
      if(method!=="GET"&&!["/api/staging/guest","/api/auth/telegram/session","/api/sync/me"].includes(routeName))
        unexpectedWrites.push(method+" "+routeName);
      return route.fulfill({status:503,contentType:"application/json",headers,body:JSON.stringify({detail:"ISOLATED_READ_FIXTURE_ONLY"})});
    };
    const energyValues=async(count,rate,available,lifetimeFloor)=>{
      await page.waitForFunction(({count,rate,available,lifetimeFloor})=>{
        const text=(selector)=>document.querySelector(selector)?.textContent?.trim();
        const total=text(".efhc-energy-stage_value");
        return text('[data-energy-chip="active-panels"] strong')===count &&
          text('[data-energy-chip="generation-rate"] strong')===rate &&
          text('[data-energy-chip="available-kwh"] strong')===available &&
          total&&/^\d+\.\d{8}$/.test(total)&&Number(total)>=lifetimeFloor&&Number(total)<lifetimeFloor+0.2;
      },{count,rate,available,lifetimeFloor},{timeout:18000});
    };
    const panelRow=async(id,min,exact=false)=>{
      const row=page.locator('[data-panel-identity="'+id+'"]');
      await row.waitFor({state:"visible",timeout:18000});
      const value=await row.locator('[data-panel-card-field="generated-kwh"] .font-semibold [data-portfolio-fit-text]').textContent();
      assert.match(value,/^\d+\.\d{8}$/);
      assert.ok(exact?Number(value)===min:Number(value)>=min&&Number(value)<min+0.2,"Cached panel generation must not disappear or become zero: "+id+" "+value);
    };
    await context.setOffline(true);
    try {
      await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
      await page.reload({waitUntil:"domcontentloaded",timeout:30000});
      await page.locator('[data-header-balance-value="204.00000000"]').first()
        .waitFor({state:"attached",timeout:12000});
      const state = await page.evaluate(({authKey}) => ({
        owner:JSON.parse(sessionStorage.getItem("efhc:resolved-display-owner")||"null")?.global_id,
        balance:document.querySelector("[data-header-balance-value]")?.getAttribute("data-header-balance-value"),
        shell:document.querySelector("#__next")?.innerHTML.length||0,
        controlled:Boolean(navigator.serviceWorker.controller),
        authToken:sessionStorage.getItem(authKey),
      }),{authKey:authSessionKey});
      assert.equal(state.owner,owner);assert.equal(state.balance,expected);
      assert.ok(state.shell>100);assert.equal(state.controlled,true);assert.equal(state.authToken,null);
      await energyValues("2","0.00001384","12.00000000",6);
      console.log("PWA_ENERGY_NONZERO_OFFLINE_RELOAD_PASS");
      await page.goto(base+"panels/",{waitUntil:"domcontentloaded",timeout:30000});
      await page.waitForFunction(()=>{
        const hero=document.querySelector('[data-panels-hero-source="panelsHero"]');
        const values=hero&&[...hero.querySelectorAll(".panels-stat-value, .efhc-game-stat_value")].map(node=>node.textContent.trim());
        return values?.join("|")==="2|0.00000692 kWh/s|0.00001384 kWh/s";
      },null,{timeout:18000});
      await page.goto(base+"panels/portfolio/",{waitUntil:"domcontentloaded",timeout:30000});
      await panelRow("PNL-00990731",1.23456789);await panelRow("PNL-00990732",2.34567890);
      assert.equal(await page.locator('[data-panel-card="active"]').count(),2);
      await page.locator('[data-panels-tab-button="archive"]').click();
      await panelRow("PNL-00990733",2.41975321,true);
      assert.equal(await page.locator('[data-panel-card="archive"]').count(),1);
      console.log("PWA_PANEL_NONZERO_ACTIVE_ARCHIVE_OFFLINE_PASS");

      // A deliberate online page entry is the existing Smart Refresh contract;
      // do not invent automatic refresh polling on a reconnect event.
      await page.route(apiPattern,routeReadFixture);fixtureInstalled=true;
      await context.setOffline(false);
      await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
      await energyValues("3","0.00002076","14.00000000",19);
      assert.ok(apiReads.includes("POST /api/sync/me"),"New snapshot must come from a real intercepted read");
      await page.goto(base+"panels/portfolio/",{waitUntil:"domcontentloaded",timeout:30000});
      await panelRow("PNL-00990734",3);
      assert.equal(await page.locator('[data-panel-card="active"]').count(),3);
      assert.ok(apiReads.includes("GET /api/panels/active"),"New panel must come from a real intercepted read");
      assert.deepEqual(unexpectedWrites,[],"Reconnection cannot replay any money command");
      console.log("PWA_ENERGY_PANEL_RECONNECT_NEW_READ_PASS",JSON.stringify({reads:[...new Set(apiReads)],unexpectedWrites}));

      // Let the real AuthSessionProvider accept a synthetic, server-shaped
      // foreign Global ID; explicitly refuse B's financial/display reads.
      // Waiting on only a manually changed marker cannot prove authority.
      foreignPhase=true;
      await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
      const waitForeignAuthority=()=>page.waitForFunction(({cacheKey,authKey,foreignOwner,foreignCredential})=>{
        const marker=JSON.parse(sessionStorage.getItem("efhc:resolved-display-owner")||"null");
        const cache=JSON.parse(sessionStorage.getItem(cacheKey)||"null");
        const auth=JSON.parse(sessionStorage.getItem(authKey)||"null");
        return marker?.global_id===foreignOwner&&marker.principal==="browser"&&!marker.pending&&
          auth?.access_token===foreignCredential&&cache?.owner===foreignOwner&&
          cache.entries.every(entry=>entry.key[1]===foreignOwner);
      },{cacheKey:ownerCacheKey,authKey:authSessionKey,foreignOwner,foreignCredential},{timeout:18000});
      const unknownAfterAuthority=async phase=>{
        await waitForeignAuthority();
        await page.locator(".efhc-energy-stage_value").waitFor({state:"visible",timeout:12000});
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
        const unknown=await page.evaluate(({cacheKey})=>({
          owner:JSON.parse(sessionStorage.getItem("efhc:resolved-display-owner")||"null")?.global_id,
          cachedOwner:JSON.parse(sessionStorage.getItem(cacheKey)||"null")?.owner,
          total:document.querySelector(".efhc-energy-stage_value")?.textContent?.trim()??null,
          count:document.querySelector('[data-energy-chip="active-panels"] strong')?.textContent?.trim()??null,
          rate:document.querySelector('[data-energy-chip="generation-rate"] strong')?.textContent?.trim()??null,
        }),{cacheKey:ownerCacheKey});
        console.log("PWA_FOREIGN_OWNER_VERIFIED_DISPLAY",JSON.stringify({phase,unknown,foreignSessionReads}));
        assert.equal(unknown.owner,foreignOwner);assert.equal(unknown.cachedOwner,foreignOwner);
        assert.notEqual(unknown.rate,"0.00002076");assert.notEqual(unknown.count,"3");
        assert.ok(!(Number(unknown.total)>=19),"Foreign owner must not inherit the prior lifetime generation");
        return unknown;
      };
      assert.ok(await waitForeignAuthority(),"Foreign fixture auth and owner resolution must complete");
      assert.ok(foreignSessionReads>0,"The actual auth/session authority must be queried");
      await unknownAfterAuthority("online owner transition");
      await context.setOffline(true);
      await page.reload({waitUntil:"domcontentloaded",timeout:30000});
      const unknown=await unknownAfterAuthority("offline reload");
      await page.goto(base+"panels/portfolio/",{waitUntil:"domcontentloaded",timeout:30000});
      await page.locator("#panelsPortfolioPage").waitFor({state:"visible",timeout:12000});
      await waitForeignAuthority();
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      assert.equal(await page.locator('[data-panel-identity^="PNL-0099073"]').count(),0,"Foreign owner cannot inherit panel rows");
      assert.deepEqual(unexpectedWrites,[],"Foreign owner restoration must not issue money commands");
      console.log("PWA_FOREIGN_OWNER_CACHE_ISOLATED_PASS",JSON.stringify({unknownDisplay:unknown,foreignSessionReads}));
    } finally {
      await context.setOffline(true);
      await page.evaluate(({saved,cacheKey}) => {
        for(const [key,value] of Object.entries(saved.previous)) {
          if(value===null)sessionStorage.removeItem(key);
          else sessionStorage.setItem(key,value);
        }
        if(saved.oldDurable===null)localStorage.removeItem(saved.durableKey);
        else localStorage.setItem(saved.durableKey,saved.oldDurable);
        if(saved.oldForeignDurable===null)localStorage.removeItem(saved.foreignDurableKey);
        else localStorage.setItem(saved.foreignDurableKey,saved.oldForeignDurable);
        if(saved.oldGuestResume===null)localStorage.removeItem(saved.guestResumeKey);
        else localStorage.setItem(saved.guestResumeKey,saved.oldGuestResume);
      },{saved,cacheKey:ownerCacheKey}).catch(()=>undefined);
      if(fixtureInstalled)await page.unroute(apiPattern,routeReadFixture);
      await context.setOffline(false);
      await page.reload({waitUntil:"domcontentloaded",timeout:30000});
    }
  });
  await check("offline Withdraw keeps its form when stored financial read shapes are obsolete", async () => {
    const owner = "0000000042";
    const saved = await page.evaluate(({owner,cacheKey}) => {
      const markerKey = "efhc:resolved-display-owner";
      const durableKey = cacheKey + ":" + owner;
      const prior = {
        marker: sessionStorage.getItem(markerKey),
        tab: sessionStorage.getItem(cacheKey),
        durable: localStorage.getItem(durableKey),
        durableKey,
      };
      const snapshot = {
        profile: {
          global_id:owner,username:"Offline Owner",is_vip:false,has_activ:false,
          main_balance:"5000000.12345678",bonus_balance:"0.00000000",
          available_kwh:"0.00000000",total_generated_kwh:"0.00000000",
          gen_per_sec_base:"0.00000692",gen_per_sec_vip:"0.00000741",
        },
        panels:{active_count:0,total_generated_by_panels:"0.00000000",nearest_expire_at:null},
        exchange_preview:{ok:true,available_kwh:"0.00000000",
          max_exchangeable_kwh:"0.00000000",rate_kwh_to_efhc:"1.00000000",detail:""},
        meta:{server_now_iso:"2026-11-13T00:00:00Z",
          gen_per_sec_effective:"0.00000692",next_scheduler_eta_sec:0,fallback_task_id:null},
      };
      const stored = {owner,lastHumanVisitAt:Date.now(),entries:[
        {key:["syncSnapshot",owner],data:snapshot,updatedAt:Date.now()-2000},
        {key:["withdrawals",owner,"list","all"],
          data:{pages:{items:[]}},updatedAt:Date.now()-2000},
        {key:["withdrawals",owner,"balance-history"],
          data:[null],updatedAt:Date.now()-2000},
      ]};
      sessionStorage.setItem(markerKey,JSON.stringify({global_id:owner,principal:"browser"}));
      sessionStorage.setItem(cacheKey,JSON.stringify(stored));
      localStorage.setItem(durableKey,JSON.stringify(stored));
      return prior;
    },{owner,cacheKey:ownerCacheKey});
    await context.setOffline(true);
    try {
      await page.goto(base+"withdraw/",{waitUntil:"domcontentloaded",timeout:30000});
      await page.locator('[data-public-surface="withdraw"]').waitFor({
        state:"attached",timeout:16000,
      });
      const state = await page.evaluate(cacheKey => {
        const restored = JSON.parse(sessionStorage.getItem(cacheKey) || "null");
        return {
          active:document.querySelector('[data-public-surface="withdraw"]') !== null,
          error:document.querySelector('[data-safe-error-state]') !== null,
          balance:document.querySelector('[data-header-balance-value]')?.getAttribute("data-header-balance-value"),
          owner:restored?.owner,
          invalid:restored?.entries?.some(entry=>entry?.key?.[0]==="withdrawals"),
        };
      },ownerCacheKey);
      assert.equal(state.active,true,"Withdraw page must not be replaced by a generic error");
      assert.equal(state.error,false,"The failed cache read must not render the 500 surface");
      assert.equal(state.balance,"5000000.12345678","Valid same-owner balance must survive cache filtering");
      assert.equal(state.owner,owner,"Hydration must validate the actual owner");
      assert.equal(state.invalid,false,"Malformed Withdraw queries must not be rehydrated");
      const history=page.locator(".efhc-withdraw-requests-history");
      assert.equal(await history.locator("[data-withdraw-requests-layout]").count(),0,"Empty history must not render a blank feed");
      assert.equal(await history.locator(".efhc-withdraw-requests-actions").count(),0,"No cursor must not render a blank pagination row");
      const previousSize=page.viewportSize();
      try {
        for(const width of [320,390]) {
          await page.setViewportSize({width,height:844});
          const trigger=history.locator("[data-withdraw-filter-trigger]");
          const root=history.locator("[data-withdraw-filter-root]");
          const disclosure=history.locator("[data-withdraw-filter-disclosure]");
          const all=history.locator('[data-withdraw-filter-option="all"]');
          assert.equal(await trigger.getAttribute("aria-expanded"),"false","Filter starts collapsed");
          assert.equal(await all.getAttribute("aria-pressed"),"true","All is selected by default");
          await trigger.click();
          await page.waitForFunction(()=>document.querySelector("[data-withdraw-filter-disclosure]").getBoundingClientRect().height>=176);
          const paint=await root.evaluate(el=>{
            const menu=el.querySelector("[data-withdraw-filter-menu]"),frame=menu.getBoundingClientRect(), heading=el.querySelector("h2").getBoundingClientRect(),trigger=el.querySelector("[data-withdraw-filter-trigger]").getBoundingClientRect();
            const probe=document.createElement("span");probe.style.color="var(--efhc-ct-accent)";probe.style.backgroundColor="color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)";el.append(probe);
            const expected=getComputedStyle(probe),ink=expected.color,fill=expected.backgroundColor;probe.remove();
            const rows=[...menu.querySelectorAll("[data-withdraw-filter-option]")].map(node=>{const rect=node.getBoundingClientRect(),css=getComputedStyle(node);return {top:Math.round(rect.top),inside:rect.left>=frame.left-1&&rect.right<=frame.right+1,height:rect.height,edge:css.borderTopWidth,color:css.color,selected:node.getAttribute("aria-pressed")==="true"};});
            return {rows,ink,fill,actual:getComputedStyle(menu).backgroundColor,edge:getComputedStyle(menu).borderTopWidth,aligned:Math.abs((heading.top+heading.bottom)/2-(trigger.top+trigger.bottom)/2)<2&&trigger.left>=heading.right,overflow:menu.scrollWidth>menu.clientWidth+1};
          });
          assert.equal(await history.locator('[data-withdraw-filter-option="CANCELED"]').count(),0);assert.equal(paint.rows.length,4);assert.equal(new Set(paint.rows.map(row=>row.top)).size,4,"Four stacked options");
          assert.ok(paint.rows.every(row=>row.inside&&row.height>=44),JSON.stringify(paint));
          assert.ok(paint.aligned&&!paint.overflow,JSON.stringify(paint));assert.equal(paint.edge,"1px");assert.equal(paint.actual,paint.fill);
          assert.deepEqual(paint.rows.map(row=>row.edge),["0px","1px","1px","1px"]);assert.equal(paint.rows.find(row=>row.selected).color,paint.ink);
          await history.locator('[data-withdraw-filter-option="PAID"]').click();
          await page.waitForFunction(()=>document.querySelector("[data-withdraw-filter-disclosure]").getBoundingClientRect().height<1);
          assert.equal(await trigger.getAttribute("aria-expanded"),"false");await trigger.click();
          assert.equal(await history.locator('[data-withdraw-filter-option="PAID"]').getAttribute("aria-pressed"),"true");
          await all.click();await page.waitForFunction(()=>document.querySelector("[data-withdraw-filter-disclosure]").getBoundingClientRect().height<1);
          const type=await page.locator('[data-public-surface="withdraw"]').evaluate(shell=>{
            const font=selector=>parseFloat(getComputedStyle(shell.querySelector(selector)).fontSize);
            const values=[...shell.querySelectorAll('[data-withdraw-fit-value]')].map(label=>{
              const text=label.querySelector("[data-portfolio-fit-text]");
              return {nowrap:getComputedStyle(label).whiteSpace,width:label.clientWidth,textWidth:text.getBoundingClientRect().width};
            });
            return {title:font(".efhc-game-title"),card:font(".efhc-withdraw-create-card > .text-lg.font-semibold"),
              input:font("[data-withdraw-amount-input]"),action:font('[data-withdraw-action="create"]'),values};
          });
          assert.ok(type.title>type.card && type.card>type.action,JSON.stringify(type));
          assert.equal(type.input,16,"The editable amount retains comfortable focus size");
          assert.ok(type.values.length===2 && type.values.every(x=>x.nowrap==="nowrap"&&x.textWidth<=x.width+1),JSON.stringify(type));
        }
      } finally {
        if(previousSize) await page.setViewportSize(previousSize);
      }
      // Input and restored draft can end in a dot while a user is typing.
      // This is a read-only local fixture; never submit a withdrawal.
      const amount=page.locator("[data-withdraw-amount-input]");
      await amount.fill("10.");
      await page.waitForFunction(()=>document.querySelector("[data-withdraw-amount-input]")?.getAttribute("aria-invalid")==="true");
      assert.equal(await page.locator('[data-withdraw-action="create"]').isDisabled(),true,"Incomplete amount cannot be submitted");
      assert.equal(await page.locator('[data-public-surface="withdraw"]').isVisible(),true,"An unfinished amount must not crash Withdraw");
      await page.reload({waitUntil:"domcontentloaded",timeout:30000});
      await page.waitForFunction(()=>document.querySelector("[data-withdraw-amount-input]")?.value==="10.");
      assert.equal(await page.locator('[data-withdraw-action="create"]').isDisabled(),true,"Restoring an incomplete draft stays safe");
      await amount.fill("10.5");
      await page.waitForFunction(()=>document.querySelector("[data-withdraw-amount-input]")?.getAttribute("data-amount-state")==="valid");
      const amountPaint=()=>amount.evaluate(el=>{
        const s=getComputedStyle(el);return {color:s.color,stroke:s.borderTopColor,bg:s.backgroundColor,img:s.backgroundImage};
      });
      await amount.blur();
      const readFormPlacement=()=>page.locator(".efhc-withdraw-create-card").evaluate(root=>{
        const x=n=>n?.getBoundingClientRect();
        const edge=x(root)?.top||0, round=v=>Math.round(v*10)/10;
        const input=x(root.querySelector("[data-withdraw-amount-input]"));
        const helper=x(root.querySelector("#efhc-withdraw-amount-helper"));
        const wallet=x(root.querySelector('[data-withdraw-action="connect-wallet"]'));
        const submit=x(root.querySelector('[data-withdraw-action="create"]'));
        return {
          inputEnd:round(input.bottom-edge),helperTop:helper?round(helper.top-edge):null,helperEnd:helper?round(helper.bottom-edge):null,
          walletTop:wallet?round(wallet.top-edge):null,submitTop:round(submit.top-edge),height:round(x(root).height),
        };
      });
      const neutralPlacement=await readFormPlacement();
      await amount.fill("9.99");
      await amount.blur();
      const errorPlacement=await readFormPlacement();
      assert.equal(errorPlacement.submitTop,neutralPlacement.submitTop,"A validation error must not move Submit");
      assert.equal(errorPlacement.height,neutralPlacement.height,"A validation error must not resize the outer card");
      assert.ok(errorPlacement.helperTop>=errorPlacement.inputEnd,"The amount feedback is below the input");
      if(errorPlacement.walletTop!==null)assert.ok(errorPlacement.helperEnd<=errorPlacement.walletTop,"The amount feedback is above Connect wallet");
      await amount.fill("10.5");
      await amount.blur();
      const warm=await amountPaint();
      assert.equal(warm.color,"rgb(255, 246, 227)");
      await amount.fill("9.99");
      await amount.blur();
      assert.deepEqual(await amountPaint(),{...warm,color:"rgb(255, 144, 153)"},"Only the amount ink changes for an invalid value");
      const helper=page.locator("#efhc-withdraw-amount-helper");
      assert.deepEqual(await helper.evaluate(el=>{const s=getComputedStyle(el);return [s.borderTopWidth,s.backgroundColor,s.backgroundImage];}),["0px","rgba(0, 0, 0, 0)","none"],"Amount explanation has no border or backing");
      await page.locator(".efhc-withdraw-max-cta").click();
      await page.waitForFunction(()=>document.querySelector("[data-withdraw-amount-input]")?.value==="5000000.12345678");
      assert.deepEqual(await amountPaint(),warm,"MAX at a permitted amount keeps warm white");
      await page.evaluate(({owner,cacheKey})=>{
        for(const [storage,key] of [[sessionStorage,cacheKey],[localStorage,cacheKey+":"+owner]]){
          const raw=JSON.parse(storage.getItem(key)||"null");
          const snapshot=raw?.entries?.find(entry=>entry.key?.[0]==="syncSnapshot")?.data;
          if(!snapshot)throw new Error("Local low-balance fixture missing its cache");
          snapshot.profile.main_balance="2.00000000";
          storage.setItem(key,JSON.stringify(raw));
        }
      },{owner,cacheKey:ownerCacheKey});
      await amount.fill("2.00000000");
      await page.reload({waitUntil:"domcontentloaded",timeout:30000});
      await page.waitForFunction(()=>document.querySelector("[data-header-balance-value]")?.getAttribute("data-header-balance-value")==="2.00000000");
      assert.equal(await amount.getAttribute("aria-invalid"),"true","Already populated invalid amount is marked immediately on entry");
      assert.deepEqual(await amountPaint(),{...warm,color:"rgb(255, 144, 153)"});
      await amount.fill("");
      assert.notEqual(await amount.getAttribute("aria-invalid"),"true","Blank is neutral");
      await page.locator(".efhc-withdraw-max-cta").click();
      await page.waitForFunction(()=>document.querySelector("[data-withdraw-amount-input]")?.value==="2.00000000");
      assert.equal(await amount.getAttribute("aria-invalid"),"true","MAX cannot conceal errors below the minimum");
      assert.deepEqual(await amountPaint(),{...warm,color:"rgb(255, 144, 153)"});
      assert.equal(await page.locator('[data-withdraw-action="create"]').isDisabled(),true,"No transaction allowed under the minimum");
      assert.equal((await page.locator('body').innerText()).includes("Application error: a client-side exception"),false);

    } finally {
      await context.setOffline(false);
      await page.evaluate(({saved,cacheKey}) => {
        if (saved.marker===null)sessionStorage.removeItem("efhc:resolved-display-owner");
        else sessionStorage.setItem("efhc:resolved-display-owner",saved.marker);
        if (saved.tab===null)sessionStorage.removeItem(cacheKey);
        else sessionStorage.setItem(cacheKey,saved.tab);
        if (saved.durable===null)localStorage.removeItem(saved.durableKey);
        else localStorage.setItem(saved.durableKey,saved.durable);
      },{saved,cacheKey:ownerCacheKey}).catch(()=>undefined);
      await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
    }
  });
  await check("older Telegram WebView keeps cached Withdraw requests and static controls", async () => {
    const owner = "0000000042";
    const webviewTab = await context.newPage();
    webviewTab.on("pageerror", error => errors.push(String(error.message)));
    try {
      await webviewTab.goto(base, {waitUntil:"domcontentloaded",timeout:30000});
      await webviewTab.evaluate(({owner,cacheKey}) => {
        const stored = {owner,lastHumanVisitAt:Date.now(),entries:[{
          key:["withdrawals",owner,"list","all"],
          data:{
            pages:[{items:[{
              id:"1",global_id:owner,amount:"10.00000000",status:"PENDING",
              created_at:"2026-11-14T00:00:00Z",
              updated_at:"2026-11-14T00:00:00Z",
            }],next_cursor:null}],
            pageParams:[null],
          },
          updatedAt:Date.now()-2000,
        }]};
        sessionStorage.setItem("efhc:resolved-display-owner",JSON.stringify({
          global_id:owner,principal:"browser",
        }));
        sessionStorage.setItem(cacheKey,JSON.stringify(stored));
        localStorage.setItem(cacheKey+":"+owner,JSON.stringify(stored));
      },{owner,cacheKey:ownerCacheKey});
      // Model an older Android WebView whose array .at() API is absent.
      // This does not claim to reproduce the OWNER's native Telegram engine.
      await webviewTab.addInitScript(() => {
        Object.defineProperty(Array.prototype,"at",{
          configurable:true,writable:true,value:undefined,
        });
      });
      await context.setOffline(true);
      await webviewTab.goto(base+"withdraw/",{waitUntil:"domcontentloaded",timeout:30000});
      await webviewTab.locator('[data-public-surface="withdraw"]').waitFor({
        state:"visible",timeout:16000,
      });
      await webviewTab.locator('[data-withdraw-request-id="1"]').waitFor({
        state:"attached",timeout:16000,
      });
      const view=await webviewTab.evaluate(() => ({
        alive:Boolean(document.querySelector('[data-public-surface="withdraw"]')),
        form:Boolean(document.querySelector('[data-withdraw-amount-input]')),
        requests:document.querySelectorAll('[data-withdraw-request-id]').length,
        error:document.body.textContent?.includes("Application error: a client-side exception") || false,
      }));
      assert.equal(view.alive,true,"Withdraw static page must remain mounted");
      assert.equal(view.form,true,"The existing withdraw input must remain");
      assert.equal(view.requests,1,"Cached confirmed read-only requests must render");
      assert.equal(view.error,false,"Next.js technical exception must not replace Withdraw");
    } finally {
      await context.setOffline(false);
      await webviewTab.close();
    }
  });
  await check("offline deep links use cached React UI instead of offline fallback", async () => {
    await page.reload({waitUntil:"domcontentloaded",timeout:30000});
    await page.waitForFunction(() => Boolean(navigator.serviceWorker.controller),null,{timeout:15000});
    await context.setOffline(true);
    for(const route of ["","panels/portfolio/","faq/","hub/","admin/","shop/"]){
      await page.goto(base+route,{waitUntil:"domcontentloaded",timeout:25000});
      const rendered = await page.evaluate(() => ({
        title:document.title,
        size:document.getElementById("__next")?.innerHTML.length||0,
        text:document.body.innerText.slice(0,2200),
        worker:Boolean(navigator.serviceWorker.controller),
      }));
      assert.equal(rendered.worker,true,"SW controller lost for "+route);
      assert.ok(rendered.size>100,"React shell missing for "+route);
      assert.ok(!rendered.text.includes("EFHC is offline."),"technical fallback replaced route "+route);
      assert.ok(!rendered.text.includes("Application error"),"React error for "+route);
      console.log("PWA_OFFLINE_ROUTE_OK "+(route||"home"));
    }
    await context.setOffline(false);
  });
  await check("every exported application HTML route remains navigable without transport", async () => {
    const htmlRoutes = exportConfig.precache.filter(url =>
      url.endsWith(".html") && !/\/offline(?:-readonly)?\.html$/.test(url));
    // The old 42-route floor counted Next's generated 404/index.html. EFHC
    // deliberately removes that unapproved technical route from the export.
    assert.ok(htmlRoutes.length >= 41,"all 41 approved Next routes are required, not just six smoke pages");
    assert.ok(!htmlRoutes.some(route => /\/(?:404|500)\/(?:index\.html)?$/.test(route)),
      "retired technical error routes must not reappear in the cached page set");
    const legacyShopTargets = new Map([
      [new URL("browser-shop/",base).pathname,new URL("shop/",base).pathname],
      [new URL("browser-shop/profile/",base).pathname,new URL("shop/profile/",base).pathname],
      [new URL("browser-shop/orders/",base).pathname,new URL("shop/orders/",base).pathname],
    ]);
    const verifiedAliases = new Set();
    const inspectRoute = () => page.evaluate(() => ({
      href:location.href,
      controlled:Boolean(navigator.serviceWorker.controller),
      reactRoot:Boolean(document.querySelector("#__next")),
      bodySize:document.body.innerText.length,
      fallback:document.body.innerText.includes("EFHC is offline."),
      shopRoute:document.querySelector("main[data-browser-shop-public-route]")?.getAttribute("data-browser-shop-public-route")||null,
    }));
    const assertRouteShell = (destination,view) => assert.ok(
      view.controlled && view.reactRoot && view.bodySize>10 && !view.fallback,
      "route shell failed: "+JSON.stringify({destination,view}));
    const verifyAlias = async (requested,aliasTarget,mode) => {
      // No real handoff credential: stable benign parameters exercise the
      // redirect without authorizing an exchange or payment.
      requested.searchParams.set("offline_alias","compatibility");
      requested.hash = "offline_alias=compatibility";
      const canonical = new URL(aliasTarget,origin);
      canonical.search = requested.search;
      canonical.hash = requested.hash;
      const expectedRoute = "/" + canonical.pathname.slice(new URL(base).pathname.length).replace(/\/$/,"");
      const navigationWitness = [];
      const capture = frame => {
        if (frame===page.mainFrame()) navigationWitness.push(frame.url());
      };
      page.on("framenavigated",capture);
      try {
        await page.goto(requested.href,{waitUntil:"domcontentloaded",timeout:25000});
        // The canonical page normalizes checkout metadata after hydration
        // (adds method and serializes the fragment). Wait for the actual
        // canonical document, not a transient exact URL before normalization.
        await page.waitForURL(url=>url.origin===canonical.origin && url.pathname===canonical.pathname,
          {waitUntil:"domcontentloaded",timeout:25000});
        await page.locator('main[data-browser-shop-public-route="'+expectedRoute+'"]').waitFor({state:"attached",timeout:15000});
        const view = await inspectRoute();
        assertRouteShell(requested.pathname,view);
        assert.equal(view.shopRoute,expectedRoute,"real canonical Shop route must render");
        const landed = new URL(view.href);
        assert.equal(landed.origin,canonical.origin);
        assert.equal(landed.pathname,canonical.pathname);
        assert.equal(landed.searchParams.get("offline_alias"),"compatibility","redirect must preserve query data");
        assert.equal(new URLSearchParams(landed.hash.slice(1)).get("offline_alias"),"compatibility",
          "redirect must preserve fragment data");
        assert.ok(navigationWitness.some(href=>{
          const url=new URL(href);
          return url.origin===canonical.origin && url.pathname===canonical.pathname &&
            url.searchParams.get("offline_alias")==="compatibility" &&
            new URLSearchParams(url.hash.slice(1)).get("offline_alias")==="compatibility";
        }),"canonical navigation witness must preserve both fields");
        console.log("PWA_SHOP_ALIAS_OK",JSON.stringify({mode,from:requested.pathname,to:view.href,navigationWitness,shopRoute:view.shopRoute}));
      } catch(error) {
        const observed=await inspectRoute().catch(e=>({inspectionError:String(e),href:page.url()}));
        console.error("PWA_SHOP_ALIAS_DIAGNOSTIC",JSON.stringify({mode,from:requested.pathname,expected:canonical.href,navigationWitness,observed}));
        throw error;
      } finally {
        page.off("framenavigated",capture);
      }
    };
    const proveColdAlias = async (legacyPath,canonicalPath) => {
      // This disposable browser context deliberately has no runtime HTML
      // entry for either document. Keep native precache bytes untouched.
      const documents=[legacyPath,canonicalPath].map(path=>path+"index.html");
      const evidence=await page.evaluate(async documents=>{
        const cacheNames=await caches.keys();
        const installed=new Set();
        for(const name of cacheNames.filter(name=>name.includes("precache"))){
          for(const req of await (await caches.open(name)).keys()){
            const pathname=new URL(req.url).pathname;
            if(documents.includes(pathname))installed.add(pathname);
          }
        }
        const removed=[],remaining=[];
        if(cacheNames.includes("efhc-serwist-pages")){
          const runtime=await caches.open("efhc-serwist-pages");
          for(const req of await runtime.keys()){
            const pathname=new URL(req.url).pathname;
            if(documents.includes(pathname) && await runtime.delete(req))removed.push(pathname);
          }
          for(const req of await runtime.keys()){
            const pathname=new URL(req.url).pathname;
            if(documents.includes(pathname))remaining.push(pathname);
          }
        }
        return {installed:[...installed].sort(),removed,remaining};
      },documents);
      assert.deepEqual(evidence.installed,[...documents].sort(),"both real HTML documents must be in native precache");
      assert.deepEqual(evidence.remaining,[],"cold alias must not use a warmed runtime HTML entry");
      console.log("PWA_SHOP_COLD_ALIAS_PRECACHE",JSON.stringify({legacyPath,canonicalPath,...evidence}));
    };
    // Verify the real online redirect first, independently of cached HTML.
    const firstAlias=[...legacyShopTargets.entries()][0];
    await verifyAlias(new URL(firstAlias[0],origin),firstAlias[1],"online");
    await context.setOffline(true);
    try {
      for (const html of htmlRoutes) {
        const destination = html.endsWith("/index.html") ? html.slice(0,-"index.html".length) : html;
        const requested = new URL(destination,origin);
        const aliasTarget = legacyShopTargets.get(requested.pathname);
        if (aliasTarget) {
          await proveColdAlias(requested.pathname,aliasTarget);
          await verifyAlias(requested,aliasTarget,"offline");
          verifiedAliases.add(requested.pathname);
        } else {
          await page.goto(requested.href,{waitUntil:"domcontentloaded",timeout:25000});
          assertRouteShell(destination,await inspectRoute());
        }
      }
    } finally { await context.setOffline(false); }
    assert.deepEqual([...verifiedAliases].sort(),[...legacyShopTargets.keys()].sort(),
      "every exported temporary Shop compatibility alias must redirect to its canonical cached document");
    console.log("PWA_ALL_EXPORTED_ROUTES_OK "+htmlRoutes.length);
    results.push({name:"all_exported_routes_inventory",status:"INFO",count:htmlRoutes.length});
  });
  await check("offline reload restores local language, CT theme and audio choices before backend", async () => {
    await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
    // A real user choice first updates React state, which then persists it.
    // Writing sessionStorage without notifying a mounted app creates an invalid
    // race: its previous in-memory settings can overwrite the injected value.
    await page.waitForFunction(() => Boolean(document.documentElement.dataset.efhcLocale),null,{timeout:15000});
    await page.evaluate(({ownerCacheKey,settingsKey}) => {
      // Restore for the currently active *display owner*, if there is one;
      // never inject another Global ID or create an authorization fixture.
      const cacheOwner=JSON.parse(sessionStorage.getItem(ownerCacheKey)||"null")?.owner||null;
      sessionStorage.setItem(settingsKey,JSON.stringify({
        settings_owner:cacheOwner,lang:"ru",color_theme_id:"CT-03",global_theme_id:"03",
        theme_mode:"dark",music_enabled:true,sfx_enabled:false,reduce_motion:false,
        interface_settings_version:4,
      }));
      window.dispatchEvent(new Event("efhc:user-settings-ready"));
    },{ownerCacheKey,settingsKey});
    await page.locator('[data-theme-page-surface="true"][data-color-theme-id="CT-03"]').first().waitFor({state:"attached",timeout:15000});
    await context.setOffline(true);
    try {
      for (const route of ["","panels/",""]) {
        await page.goto(base+route,{waitUntil:"domcontentloaded",timeout:25000});
        // Editing-only theme dots are absent in normal USER mode. Verify the
        // real, rendered USER shell color token rather than a hidden editor.
        await page.locator('[data-theme-page-surface="true"][data-color-theme-id="CT-03"]').first().waitFor({state:"attached",timeout:15000});
        assert.equal(await page.locator("html").getAttribute("data-efhc-locale"),"ru","offline app must hydrate saved locale");
        const settings=await page.evaluate(key => JSON.parse(sessionStorage.getItem(key)||"null"),settingsKey);
        assert.equal(settings?.lang,"ru");
        assert.equal(settings?.color_theme_id,"CT-03");
        assert.equal(settings?.music_enabled,true);
        assert.equal(settings?.sfx_enabled,false);
        if (!route) {
          await page.locator(".efhc-energy-stage_eyebrow").waitFor({state:"visible",timeout:15000});
          // The root locale can update before React commits translated text.
          // Require the actual USER caption, never just the locale attribute.
          await page.waitForFunction(() =>
            document.querySelector(".efhc-energy-stage_eyebrow")?.textContent?.trim() === "Энергия",
            null, {timeout:15000});
          const title=(await page.locator(".efhc-energy-stage_eyebrow").innerText()).trim();
          assert.equal(title,"Энергия","visible language must match cached Russian preference");
        }
      }
    } finally { await context.setOffline(false); }
  });
  await check("Exchange and Withdraw use their real template controls and keep card bounds on narrow screens", async () => {
    const canon = JSON.parse(await readFile(new URL("./source-interface-contract.json", import.meta.url), "utf8"));
    const deviceSettingsKey = (await readFile(new URL("../../../frontend/src/lib/settings.ts", import.meta.url), "utf8"))
      .match(/\bconst DEVICE_VIEW_KEY\s*=\s*["']([^"']+)["']/)?.[1];
    assert.ok(deviceSettingsKey, "Device view settings key must come from the production owner");
    const pickerContext = await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    try {
      await pickerContext.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
      await pickerContext.addInitScript(({key,defaults}) => {
        if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify({
          lang:"ru", interface_settings_version:4, color_theme_id:"CT-01",
          interface_variants:defaults, music_enabled:false,
        }));
      },{key:settingsKey,defaults:canon.DEFAULTS});
      const tab=await pickerContext.newPage();
      const gear=tab.locator('.efhc-interface-customization-button[data-interface-customization-control="true"]');
      for (const [group,route,initial,selected] of [
        ["XH","exchange/","XH-01","XH-03"],["WD","withdraw/","WD-01","WD-24"],
      ]) {
        const surface='[data-interface-variant-group="'+group+'"]';
        const attr='data-'+group.toLowerCase();
        for (const width of [320,390]) {
          await tab.setViewportSize({width,height:844});
          await tab.goto(base+route,{waitUntil:"domcontentloaded",timeout:25000});
          await gear.click();
          const selector=tab.locator(surface).first();
          const expectVariant=id=>tab.waitForFunction(({surface,attr,id})=>document.querySelector(surface)?.getAttribute(attr)===id,{surface,attr,id:canon.SOURCE_STYLE[group][id]||id});
          const before=width===320?initial:selected;
          const next=width===320?selected:initial;
          await expectVariant(before);
          await selector.press(width===320?"ArrowRight":"ArrowLeft");
          await expectVariant(next);
          if(group==="WD"){
            await tab.waitForFunction(value=>document.documentElement.dataset.userSquarePage===value,next==="WD-24"?"true":"false");
            if(width===320){
              await selector.press("ArrowRight");await expectVariant("WD-25");
              const summary=tab.locator(".efhc-withdraw-summary-list");
              const shape=await summary.evaluate(el=>{const s=getComputedStyle(el),rows=[...el.querySelectorAll(".efhc-withdraw-summary-row")].map(r=>{const label=r.querySelector(".efhc-withdraw-summary-label"),value=r.querySelector(".efhc-withdraw-summary-value"),a=label.getBoundingClientRect(),b=value.getBoundingClientRect();return {right:getComputedStyle(value).textAlign,paired:a.right<=b.left+.5,divider:getComputedStyle(r).borderBottomWidth}});return {border:s.borderTopWidth,rows};});
              assert.equal(shape.border,"0px");assert.deepEqual(shape.rows,[{right:"right",paired:true,divider:"1px"},{right:"right",paired:true,divider:"0px"}]);
              await selector.press("ArrowLeft");await expectVariant("WD-24");
            }
          }
          if(group==="XH"){
            const position=canon.REGISTRY.XH.indexOf(next)+1;
            assert.match(await selector.getAttribute("aria-label"),new RegExp(position+" из "+canon.REGISTRY.XH.length));
            const nextChoice=canon.REGISTRY.XH[position%canon.REGISTRY.XH.length];
            await selector.press("ArrowRight");
            await expectVariant(nextChoice);
            await selector.press("ArrowLeft");
            await expectVariant(next);
            for(let i=0;i<canon.REGISTRY.XH.length;i++){
              const pos=(canon.REGISTRY.XH.indexOf(next)+i+1)%canon.REGISTRY.XH.length;
              await selector.press("ArrowRight");
              await expectVariant(canon.REGISTRY.XH[pos]);
            }
          }
          await gear.click();
          await tab.waitForFunction(()=>document.querySelector('.efhc-interface-customization-button[data-interface-customization-control="true"]')?.getAttribute("data-mode")==="idle");
          await tab.waitForFunction(({key,group,next})=>JSON.parse(localStorage.getItem(key)||"null")?.interface_variants?.[group]===next,{key:deviceSettingsKey,group,next});
          await tab.reload({waitUntil:"domcontentloaded",timeout:25000});
          await expectVariant(next);
          const bounds=await tab.locator(group==="XH"?".efhc-exchange-shell":".efhc-withdraw-shell").evaluate(shell=>{
            const rect=shell.getBoundingClientRect();
            return [...shell.querySelectorAll(":scope > :is(.efhc-game-hero,.efhc-card,.efhc-exchange-body-variant)")].map(node=>{
              const b=node.getBoundingClientRect();
              return {left:b.left,right:b.right,outerLeft:Math.max(0,rect.left),outerRight:Math.min(innerWidth,rect.right)};
            });
          });
          assert.ok(bounds.length>=2,group+" real route cards must render");
          for (const b of bounds) assert.ok(b.left>=b.outerLeft-1 && b.right<=b.outerRight+1,group+" "+width+" visible cards must fit: "+JSON.stringify(b));
        }
      }
    } finally { await pickerContext.close(); }
  });
  await check("all ten color themes keep Energy and Referrals progress within rails offline", async () => {
    await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
    const previous=await page.evaluate(key=>sessionStorage.getItem(key),settingsKey);
    const themes=Array.from({length:10},(_,i)=>"CT-"+String(i+1).padStart(2,"0"));
    let verified=0;
    const exchangeInsets = new Map();
    await context.setOffline(true);
    try {
      for(const ct of themes){
        await page.evaluate(({key,ct})=>{
          const current=JSON.parse(sessionStorage.getItem(key)||"null");
          if(!current) throw Error("Expected cached UI settings before theme progress sweep");
          current.color_theme_id=ct;
          current.global_theme_id=ct.slice(3);
          sessionStorage.setItem(key,JSON.stringify(current));
          window.dispatchEvent(new Event("efhc:user-settings-ready"));
        },{key:settingsKey,ct});
        for(const route of ["","referrals/","tasks/","exchange/","withdraw/"]){
          await page.goto(base+route,{waitUntil:"domcontentloaded",timeout:25000});
          await page.locator(`[data-theme-page-surface="true"][data-color-theme-id="${ct}"]`).first().waitFor({state:"attached",timeout:12000});
          if(["tasks/","exchange/","referrals/"].includes(route)){
            const hero=page.locator(":is(.efhc-tasks-shell,.efhc-exchange-shell,.efhc-referrals-shell) > .efhc-game-hero");
            await hero.waitFor({state:"attached",timeout:12000});
            assert.equal(await hero.locator(".efhc-game-detail").count(),0,route+" removed descriptive copy stays off the top panel");
          }
          if(["tasks/","exchange/","withdraw/"].includes(route)){
            const summary=page.locator(":is(.efhc-tasks-shell,.efhc-exchange-shell,.efhc-withdraw-shell) > .efhc-game-hero");
            await summary.waitFor({state:"attached",timeout:12000});
            const paintAtCurrentViewport = () => summary.evaluate(hero=>{
              const root=hero.parentElement;
              const [target,key,variants]=root.matches(".efhc-tasks-shell")?[root,"tg",["TG-01"]]
                :root.matches(".efhc-withdraw-shell")?[root,"wd",["WD-01","WD-21"]]
                :[hero,"xh",["XH-01","XH-04","XH-12","XH-02","XH-10"]];
              const original=target.dataset[key];
              const probe=document.createElement("div");
              probe.style.backgroundColor="color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)";
              root.append(probe);
              const css=node=>{const x=getComputedStyle(node);return [x.backgroundColor,x.backgroundImage,x.borderTopWidth,x.boxShadow];};
              const snapshots=[];
              try {
                for(const id of variants){
                  target.dataset[key]=id;
                  const cards=root.matches(".efhc-withdraw-shell")?[...root.querySelectorAll(":scope > :is(.efhc-withdraw-create-card,.efhc-withdraw-requests-history,.efhc-withdraw-export-card)")]:[];
                  const stats = key === "xh" && hero.querySelector(".efhc-game-stats");
                  const summaryRow = key === "wd" && hero.querySelector(".efhc-withdraw-summary-row");
                  const outer=hero.getBoundingClientRect();
                  const rows=stats && [...stats.querySelectorAll(".efhc-game-stat")].map(row=>row.getBoundingClientRect());
                  const px=n=>Math.round(n*100)/100;
                  const insets=rows?.length ? [
                    px(Math.min(...rows.map(r=>r.left))-outer.left),
                    px(outer.right-Math.max(...rows.map(r=>r.right))),
                    px(outer.bottom-Math.max(...rows.map(r=>r.bottom)))
                  ] : null;
                  snapshots.push({id,hero:css(hero),cards:cards.map(css),expected:getComputedStyle(probe).backgroundColor,
                    insets, inset:getComputedStyle(hero.querySelector(".efhc-game-hero_content")).paddingTop,
                    stats:stats ? {border:getComputedStyle(stats).borderTopWidth,gap:parseFloat(getComputedStyle(stats).rowGap),
                      bodyGap:stats.querySelector(".efhc-game-stat").getBoundingClientRect().top - hero.querySelector(".efhc-game-title").getBoundingClientRect().bottom,
                      rowBorders:[...stats.querySelectorAll(".efhc-game-stat")].map(row=>getComputedStyle(row).borderTopWidth),
                      dividers:[...stats.querySelectorAll(".efhc-game-stat")].map(row=>getComputedStyle(row).borderBottomWidth)} : null,
                    summaryInset:summaryRow ? parseFloat(getComputedStyle(summaryRow).paddingInlineStart) : null});
                }
                return snapshots;
              } finally {
                if(original===undefined) delete target.dataset[key];
                else target.dataset[key]=original;
                probe.remove();
              }
            });
            const paints = await paintAtCurrentViewport();
            if(route==="exchange/") {
              const previous=page.viewportSize();
              let compact;
              try{
                await page.setViewportSize({width:320,height:previous.height});
                compact=await paintAtCurrentViewport();
              }finally{
                await page.setViewportSize(previous);
              }
              for(const [width,samples] of [[previous.width,paints],[320,compact]]) {
                for(const {id,insets,stats} of samples) {
                  assert.ok(insets && Math.min(...insets)>0, ct+" "+id+" "+width+" visible inner contour");
                  assert.ok(Math.max(...insets)-Math.min(...insets)<=2, ct+" "+id+" "+width+" comparable side/bottom clearances "+JSON.stringify(insets));
                  if(["XH-02","XH-10"].includes(id)){
                    assert.equal(stats.border,id==="XH-02"?"1px":"0px",ct+" "+id+" grouped outline");
                    assert.deepEqual(stats.rowBorders,["0px","0px","0px"],ct+" "+id+" no separate row frames");
                    assert.deepEqual(stats.dividers,["1px","1px","0px"],ct+" "+id+" two dividers");
                  }
                  const key=width+"/"+id;
                  const values=[insets,Math.round(stats.bodyGap*100)/100];
                  if(!exchangeInsets.has(key)) exchangeInsets.set(key,values);
                  else assert.deepEqual(values,exchangeInsets.get(key),ct+" "+key+" palette never changes layout");
                }
              }
            }
            for(const {id,hero,cards,expected,inset,stats,summaryInset} of paints){
              assert.deepEqual(hero,[expected,"none","1px","none"],ct+" "+route+" "+id+" Referrals surface");
              assert.equal(inset,"0px",ct+" "+route+" no doubled heading inset");
              if(route==="exchange/") assert.ok(stats && stats.bodyGap>=6,ct+" "+id+" Exchange title is separated from the first frame");
              if(route==="withdraw/") {
                assert.equal(cards.length,3,ct+" all Withdraw body cards");
                if(id==="WD-21")assert.equal(summaryInset,0,ct+" flat summary has no second inset");
                else assert.ok(summaryInset>=8,ct+" "+id+" Withdraw text has an inset from the summary border");
              }
              for(const card of cards) assert.deepEqual(card,hero,ct+" Withdraw body uses the same finish");
            }
          }
          if(route==="exchange/"||route==="withdraw/"){
            const actual=await page.locator(".efhc-independent-shell").evaluate(shell=>{
              const stack=document.createElement("div"),list=document.createElement("div");
              const probe=document.createElement("span");
              stack.className="efhc-user-toast-stack";list.className="efhc-user-toast-list";
              probe.style.borderTopColor="var(--efhc-ct-border)";
              stack.append(list);shell.append(stack,probe);
              try {
                const expected=getComputedStyle(probe).borderTopColor;
                return ["success","error","info"].map(kind=>{
                  const notification=document.createElement("div"), label=document.createElement("span");
                  notification.className="efhc-user-toast";notification.dataset.toastKind=kind;
                  // Exchange uses the regular shared toast without a frame override.
                  notification.setAttribute("role",kind==="error"?"alert":"status");
                  label.className="efhc-user-toast-message"; label.textContent="Обмен выполнен";
                  notification.append(label);list.append(notification);
                  const style=getComputedStyle(notification),text=getComputedStyle(label);
                  return [expected,style.borderTopColor,style.borderTopWidth,text.color,text.fontWeight];
                });
              } finally {stack.remove();probe.remove();}
            });
            for (const [accent,frame,width,ink,weight] of actual)
              assert.deepEqual([frame,width,ink,weight],[accent,"1px","rgb(255, 255, 255)","400"],ct+" "+route+" ordinary toast follows frame and white-text contract");
          }
          if(route==="withdraw/") continue;
          if(route==="exchange/"){
            assert.equal(await page.locator('.efhc-exchange-history-boundary,[data-exchange-runtime-proof] [data-open-profile="history"]').count(),0,"Exchange must not offer the removed shortcut");
            const paint=await page.locator(".efhc-exchange-shell").evaluate(root=>{
              const hero=getComputedStyle(root.querySelector(".efhc-exchange-hero"));
              const button=root.querySelector('[data-exchange-max-action="true"]');
              const max=getComputedStyle(button);
              return {stroke:[hero.borderTopWidth,hero.borderRightWidth,hero.borderBottomWidth,hero.borderLeftWidth],
                shadow:hero.boxShadow, maxText:button.textContent.trim(), maxBackground:max.backgroundColor,
                maxStroke:max.borderTopWidth};
            });
            assert.deepEqual(paint.stroke,["1px","1px","1px","1px"],ct+" Exchange summary has one CSS-pixel stroke");
            assert.ok(!paint.shadow.includes("inset"),ct+" Exchange summary has no extra hard ring");
            assert.equal(paint.maxText,"MAX");
            assert.equal(paint.maxStroke,"1px");
            assert.equal(paint.maxBackground,await page.locator(".efhc-exchange-shell").evaluate(el=>{const probe=document.createElement("span");probe.style.backgroundColor="color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)";el.append(probe);const color=getComputedStyle(probe).backgroundColor;probe.remove();return color;}));
            const frame=await page.locator(".efhc-exchange-shell .efhc-exchange-card-variant[data-xc]").evaluate(card=>{
              const inner=card.querySelector(".efhc-exchange-action-surface");
              const paint=node=>{const css=getComputedStyle(node);return [css.backgroundColor,css.backgroundImage];};
              const edge=getComputedStyle(card);
              return {frame:paint(card),inner:paint(inner),border:edge.borderTopWidth,borderStyle:edge.borderTopStyle,
                height:card.getBoundingClientRect().height};
            });
            assert.deepEqual(frame.frame,["rgba(0, 0, 0, 0)","none"],ct+" Exchange second frame has no backing");
            assert.deepEqual(frame.inner,frame.frame,ct+" Exchange second frame has no extra inner backing");
            assert.equal(frame.border,"1px",ct+" Exchange second outline is preserved");
            assert.ok(frame.borderStyle!=="none"&&frame.height>0,ct+" Exchange form remains visible");
            const row=page.locator(".efhc-exchange-shell .efhc-exchange-canonical-row");
            assert.deepEqual(await row.evaluate(el=>{
              const s=getComputedStyle(el);return [s.backgroundColor,s.backgroundImage];
            }),frame.frame,ct+" no amount availability strip backing");
            const field=page.locator('.efhc-exchange-shell input[data-exchange-amount-input="kwh"]');
            const fieldPaint=()=>field.evaluate(el=>{
              const s=getComputedStyle(el),probe=document.createElement("span");
              el.parentElement.append(probe);
              const token=name=>{probe.style.color="var("+name+")";return getComputedStyle(probe).color;};
              try{
                const r=el.getBoundingClientRect();
                return {edge:s.borderTopColor,widths:[s.borderTopWidth,s.borderRightWidth,s.borderBottomWidth,s.borderLeftWidth],
                  outline:s.outlineStyle,shadow:s.boxShadow,radius:s.borderTopLeftRadius,shape:[r.width,r.height],
                  backing:[s.backgroundColor,s.backgroundImage],
                  normal:token("--efhc-ct-border-strong")};
              }finally{probe.remove();}
            });
            await field.blur();
            const before=await fieldPaint();
            await field.focus();
            await page.waitForFunction(()=>{
              const el=document.querySelector('.efhc-exchange-shell input[data-exchange-amount-input="kwh"]');
              return el===document.activeElement&&getComputedStyle(el).outlineStyle==="none";
            });
            const focused=await fieldPaint();
            assert.equal(before.edge,before.normal,ct+" amount uses the theme border");
            assert.equal(focused.edge,before.edge,ct+" focus keeps the same theme color and intensity");
            for(const state of [before,focused]) assert.deepEqual([state.widths,state.outline,state.shadow],[["1px","1px","1px","1px"],"none","none"],ct+" single border without extra ring");
            assert.deepEqual([focused.radius,focused.shape],[before.radius,before.shape],ct+" focus preserves field geometry");
            const fieldShade=await field.evaluate((el,shade)=>{
              const probe=document.createElement("span");
              probe.style.setProperty("background-color",shade,"important");
              if(!probe.style.backgroundColor)throw new Error("Invalid independent color "+shade);
              document.body.append(probe);
              try{return getComputedStyle(probe).backgroundColor;}finally{probe.remove();}
            },userNeutralShade(ct,5,100));
            assert.deepEqual(before.backing,[fieldShade,"none"],ct+" amount uses shared backing in rest state");
            assert.deepEqual(focused.backing,before.backing,ct+" focus retains shared field backing");
            await field.blur();
            console.log("EXCHANGE_AMOUNT_SHARED_BACKING_PASS "+ct);
            console.log("EXCHANGE_AMOUNT_SINGLE_THEME_BORDER_PASS "+ct);
            console.log("EXCHANGE_SECOND_FRAME_NO_BACKING "+ct);
            continue;
          }
          if(route==="tasks/"){
            const tasks=page.locator('[data-tasks-window="shared"]');
            await tasks.waitFor({state:"attached"});
            const flow=await tasks.evaluate(root=>[getComputedStyle(root).outlineStyle,getComputedStyle(root.querySelector(".efhc-tasks-grid")).overflowY]);
            assert.deepEqual(flow,["none","visible"],ct+" Tasks keep one scroll with no external frame");
            continue;
          }
          if(route==="referrals/"){
            const invitePaint=await page.locator('[data-referrals-invite-boundary]').evaluate(card=>{
              const nodes=[card.querySelector('[data-referral-link-main]'),card.querySelector('[data-referral-action="copy-link"]')];
              const expected=document.createElement("div");
              expected.style.borderColor="rgba(var(--efhc-ct-accent-rgb), .30)";
              expected.style.setProperty("background-color","color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)","important");
              card.append(expected);
              try {
                const fieldEdge=getComputedStyle(expected).borderTopColor;
                expected.style.borderColor="rgba(var(--efhc-ct-accent-rgb), .42)";
                const copyEdge=getComputedStyle(expected).borderTopColor;
                return {expected:[fieldEdge,copyEdge], background:getComputedStyle(expected).backgroundColor, actual:nodes.map(node=>{
                  const css=getComputedStyle(node);
                  return [css.backgroundColor,css.backgroundImage,css.borderTopWidth,css.borderTopLeftRadius,css.borderTopColor];
                })};
              } finally { expected.remove(); }
            });
            for(const [index,paint] of invitePaint.actual.entries()) {
              assert.deepEqual(paint.slice(0,3),[invitePaint.background,"none","1px"],ct+" referral controls");
              assert.equal(paint[4],invitePaint.expected[index],ct+" referral edge color must be the current theme");
            }
            assert.equal(invitePaint.actual[0][3],invitePaint.actual[1][3],ct+" referral field and button corner radius");
            const toastBorder=await page.locator(".efhc-independent-shell").evaluate(shell=>{
              const fixture=document.createElement("div");
              const expected=document.createElement("div");
              fixture.className="efhc-user-toast";
              fixture.dataset.toastKind="success";
              fixture.dataset.toastFrame="theme-border";
              expected.style.borderColor="var(--efhc-ct-border)";
              shell.append(fixture,expected);
              try{return [getComputedStyle(fixture).borderTopColor,getComputedStyle(expected).borderTopColor];}
              finally{fixture.remove();expected.remove();}
            });
            assert.equal(toastBorder[0],toastBorder[1],ct+" link copied outline uses accent");
            const root=page.locator('[data-referral-achievement-nodes="true"]');
            await root.waitFor({state:"attached",timeout:12000});
            const colors=await root.evaluate(rail=>{
              const nodes=[...rail.querySelectorAll("[data-referral-level-state]")];
              const first=nodes[0];
              const original=first.getAttribute("data-referral-level-state");
              const dot=node=>node.querySelector("[data-referral-achievement-dot]");
              const read=node=>({
                border:getComputedStyle(dot(node)).borderTopColor,
                shadow:getComputedStyle(dot(node)).boxShadow,
                digit:getComputedStyle(dot(node)).color,
                label:getComputedStyle(node.querySelector("strong")).color,
                threshold:getComputedStyle(node.querySelector("small")).color,
              });
              const actual=nodes.filter(n=>n.dataset.referralLevelState!=="reached").map(read);
              try {
                first.setAttribute("data-referral-level-state","next");
                const next=read(first);
                first.setAttribute("data-referral-level-state","reached");
                const reached=read(first);
                const track=rail.querySelector(".efhc-referral-achievement-track");
                const idleTrack=getComputedStyle(track).backgroundColor;
                const fill=getComputedStyle(track.firstElementChild).backgroundColor;
                return {actual,next,reached,idleTrack,fill,count:nodes.length};
              } finally { first.setAttribute("data-referral-level-state",original); }
            });
            const gray="rgb(148, 163, 184)";
            assert.equal(colors.idleTrack,"rgba(148, 163, 184, 0.22)",ct+" neutral track");
            const idle={border:colors.idleTrack,shadow:"none",digit:gray,label:gray,threshold:gray};
            assert.equal(colors.count,5,ct+" must show five milestone circles");
            assert.ok(colors.actual.length>0,ct+" offline placeholder must show an unreached milestone");
            for(const color of colors.actual) assert.deepEqual(color,idle,ct+" unreached milestone");
            assert.deepEqual(colors.next,idle,ct+" next milestone must not glow before being reached");
            assert.equal(colors.reached.border,colors.fill,ct+" reached milestone uses the progress theme color");
            for(const part of ["digit","label","threshold"]){
              assert.equal(colors.reached[part],colors.fill,ct+" reached "+part+" uses the progress theme color");
            }
            assert.notEqual(colors.reached.shadow,"none",ct+" reached milestone lights up");
          }
          for(const width of [390,1440]){
            await page.setViewportSize({width,height:900});
            const selectors=route
              ? [".efhc-energy-progress-track",".efhc-referral-achievement-track"]
              : [".efhc-energy-progress-track"];
            for(const selector of selectors){
              const track=page.locator(selector).first();
              await track.waitFor({state:"attached",timeout:12000});
              const box=await track.evaluate(el=>{
                const rail=el.getBoundingClientRect(),fill=el.firstElementChild?.getBoundingClientRect();
                return {rail:rail.width,fill:fill?.width??-1,inline:el.firstElementChild?.style?.width??""};
              });
              assert.ok(Number.isFinite(box.rail)&&box.rail>0 &&
                Number.isFinite(box.fill)&&box.fill>=0&&box.fill<=box.rail+2 &&
                !/(?:NaN|Infinity|undefined)/.test(box.inline),
                "theme progress overflow "+JSON.stringify({ct,route,width,selector,box}));
              verified++;
            }
          }
        }
      }
    }finally{
      await page.evaluate(({key,previous})=>{if(previous===null)sessionStorage.removeItem(key);
        else sessionStorage.setItem(key,previous);},{key:settingsKey,previous}).catch(()=>undefined);
      await context.setOffline(false);
    }
    console.log("PWA_ALL_CT_PROGRESS_OK "+verified);
    results.push({name:"ten_theme_progress_inventory",status:"INFO",count:verified});
  });
  await check("one-pixel frame CSS stays cached and paints offline", async () => {
    const framePath = exportConfig.precache.find(asset =>
      /\/frame-thickness-contract\.[a-f0-9]{16}\.css$/.test(asset));
    assert.ok(framePath, "1px frame contract must have a hashed URL in full offline precache");
    await context.setOffline(true);
    try {
      await page.goto(base, { waitUntil: "domcontentloaded", timeout: 25000 });
      await page.waitForFunction(cssPath => [...document.styleSheets].some(sheet =>
        sheet.href && new URL(sheet.href).pathname === cssPath), framePath, { timeout: 12000 });
      const proof = await page.evaluate(async (cssPath) => {
         const cachesList = await caches.keys();
        let cached = false;
        for (const name of cachesList) {
          const cache = await caches.open(name);
          for (const request of await cache.keys()) {
            if (new URL(request.url).pathname === cssPath) {
              cached = true;
              break;
            }
          }
        }
        const coin = document.querySelector(".efhc-independent-shell[data-interface-app-mode='user'] .efhc-energy-stage_coin");
        if (!coin) throw Error("Missing rendered Energy coin for offline CSS check");
        const before = coin.getAttribute("data-ei");
        try {
          coin.setAttribute("data-ei", "EI-15");
          const computed = getComputedStyle(coin);
          return {cached, border: computed.borderTopWidth, style: computed.borderTopStyle};
        } finally {
          if (before == null) coin.removeAttribute("data-ei");
          else coin.setAttribute("data-ei", before);
        }
      }, framePath);
      assert.equal(proof.cached, true, "1px CSS absent from offline static cache");
      assert.equal(proof.border, "1px", "cached 1px frame contract not applied offline");
      assert.equal(proof.style, "solid");
    } finally {
      await context.setOffline(false);
    }
  });
  await check("offline progress indicators stay finite and inside their tracks at 390/1440", async () => {
    await context.setOffline(true);
    try {
      for (const width of [390,1440]) {
        await page.setViewportSize({width,height:900});
        for (const [route,selector] of [
          ["",".efhc-energy-progress-track"],
          ["referrals/",".efhc-energy-progress-track"],
          ["referrals/",".efhc-referral-achievement-track"],
        ]) {
          await page.goto(base+route,{waitUntil:"domcontentloaded",timeout:25000});
          await page.locator(selector).first().waitFor({state:"attached"});
          const data = await page.locator(selector).first().evaluate(track=>{
            const fill = track.firstElementChild;
            const rail = track.getBoundingClientRect();
            const widthCss = fill ? getComputedStyle(fill).width : "";
            const fillRect = fill?.getBoundingClientRect();
            return {rail:rail.width,paint:fillRect?.width ?? 0,widthCss,
              inline:fill?.style?.width ?? "",child:Boolean(fill)};
          });
          assert.equal(data.child,true,route+" "+selector+" has no progress fill");
          assert.ok(Number.isFinite(data.rail) && data.rail>=0);
          assert.ok(Number.isFinite(data.paint) && data.paint>=0 && data.paint<=data.rail+2,
            "progress fill escapes rail "+JSON.stringify({width,route,selector,data}));
          assert.ok(!/(NaN|Infinity|undefined)/i.test(data.inline),
            "invalid progress percentage "+JSON.stringify({width,route,selector,data}));
        }
        const values = await page.locator("[role=progressbar][aria-valuenow]").evaluateAll(nodes=>
          nodes.map(n=>({name:n.getAttribute("aria-label"),value:Number(n.getAttribute("aria-valuenow"))})));
        for (const item of values) assert.ok(Number.isFinite(item.value) && item.value>=0 && item.value<=100,
          "invalid accessibility percentage "+JSON.stringify(item));
      }
    } finally { await context.setOffline(false); }
  });
  await check("cold offline reopen restores app shell and interactive PNL tabs without network", async () => {
    await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
    await page.close();
    await context.setOffline(true);
    try {
      // A new browser tab is a new application open; Service Worker/CacheStorage
      // survive while the old page and its JavaScript heap no longer exist.
      page=await context.newPage();
      page.on("pageerror",error=>errors.push(String(error.message)));
      await page.goto(base+"panels/portfolio/",{waitUntil:"load",timeout:30000});
      const before=await page.evaluate(()=>({
        sw:Boolean(navigator.serviceWorker.controller),
        app:document.querySelector("#panelsPortfolioPage")!==null,
        cachePresent:Boolean(window.caches),
      }));
      assert.equal(before.sw,true);
      assert.equal(before.app,true);
      assert.equal(before.cachePresent,true);
      await page.locator('[data-panels-tab-button="archive"]').waitFor({state:"visible",timeout:12000});
      await page.waitForTimeout(400); // Give React an event-loop turn to finish hydration.
      const readIdleTab=()=>page.locator('[data-panels-tab-button][data-active="false"]').evaluate(node=>{
        const css=getComputedStyle(node);
        return [css.borderTopWidth,css.boxShadow];
      });
      assert.deepEqual(await readIdleTab(),["1px","none"]);
      await page.locator('[data-panels-tab-button="archive"]').click();
      await page.locator('[data-panels-tab-button="archive"][data-active="true"]').waitFor({
        state:"attached",timeout:10000,
      });
      assert.deepEqual(await readIdleTab(),["1px","none"]);
      await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
      await page.locator(".efhc-energy-stage").waitFor({state:"visible",timeout:12000});
      const hubPaint=await page.locator('[data-action="HUB"][data-ordinary-header-action="true"]').evaluate(node=>{
        const css=getComputedStyle(node), text=getComputedStyle(node.querySelector("span"));
        return [css.backgroundColor,css.backgroundImage,css.borderTopWidth,text.color,
          text.getPropertyValue("--tg-text").trim()];
      });
      assert.deepEqual(hubPaint.slice(0,3),[await page.locator('[data-action="HUB"]').evaluate(el=>{const probe=document.createElement("span");probe.style.backgroundColor="color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)";el.append(probe);const color=getComputedStyle(probe).backgroundColor;probe.remove();return color;}),"none","1px"]);
      const noAccent=await page.locator('[data-action="HUB"] > span').evaluate(node=>{
        const expected=document.createElement("span");
        expected.style.color="var(--tg-text)";
        node.parentElement.appendChild(expected);
        try{return getComputedStyle(node).color===getComputedStyle(expected).color;}
        finally{expected.remove();}
      });
      assert.equal(noAccent,true,"HUB label must have the neutral foreground");
    } finally { await context.setOffline(false); }
  });
  await check("An already-started locale response cannot rewrite public CacheStorage after an emergency purge", async () => {
    const race=await browser.newContext({serviceWorkers:"allow"});
    const release=Promise.withResolvers();
    const intercepted=Promise.withResolvers();
    const localeCache="efhc-serwist-locale";
    const probe=base+"locale/efhc-purge-overlap-proof.json";
    const stale=base+"locale/efhc-purge-old-proof.json";
    const scopeMarker="efhc-purge-proof-retention";
    let networkCalls=0;
    await race.route("**/*", route=>new URL(route.request().url()).origin===origin
      ? route.continue() : route.abort());
    await race.route(probe,async route=>{
      assert.ok(route.request().serviceWorker(),"The held network response must belong to Serwist");
      if(++networkCalls===1){
        intercepted.resolve();
        await release.promise;
      }
      await route.fulfill({contentType:"application/json",status:200,
        body:JSON.stringify({marker:networkCalls===1?"before-purge":"after-purge"})});
    });
    try {
      const tab=await race.newPage();
      await tab.goto(base,{waitUntil:"load",timeout:30000});
      await tab.waitForFunction(()=>Boolean(navigator.serviceWorker.controller),null,{timeout:20000});
      await tab.evaluate(async ({localeCache,stale,scopeMarker})=>{
        sessionStorage.setItem(scopeMarker,"keep");
        await (await caches.open(localeCache)).put(stale,new Response("old-translation"));
        await (await caches.open(scopeMarker)).put(stale,new Response("other-app"));
      },{localeCache,stale,scopeMarker});
      await tab.evaluate(probe=>{
        window.efhcPurgeRace=fetch(probe).then(response=>response.json());
      },probe);
      let deadline;
      try {
        await Promise.race([intercepted.promise,new Promise((_,reject)=>{
          deadline=setTimeout(()=>reject(Error("Serwist did not start the public locale request")),4000);
        })]);
      } finally {clearTimeout(deadline);}
      const cleared=await tab.evaluate(async ()=>{
        const channel=new MessageChannel();
        const result=new Promise((resolve,reject)=>{
          const timer=setTimeout(()=>{channel.port1.close();reject(Error("Emergency purge reply timeout"));},8000);
          channel.port1.onmessage=event=>{
            clearTimeout(timer);channel.port1.close();resolve(event.data);
          };
        });
        navigator.serviceWorker.controller.postMessage(
          {type:"EFHC_PWA_EMERGENCY_CLEAR_CACHE"},[channel.port2]);
        return result;
      });
      assert.equal(cleared.status,"cleared",JSON.stringify(cleared));
      release.resolve();
      assert.deepEqual(await tab.evaluate(()=>window.efhcPurgeRace),
        {marker:"before-purge"},"Purge must not cancel or block the page's legitimate network response");
      // The real network response is now complete. A previously started Serwist
      // write can settle independently of the client response; watch that full window.
      await tab.evaluate(async ({localeCache,probe,stale,scopeMarker})=>{
        const deadline=Date.now()+1250;
        do {
          if(await caches.match(probe,{cacheName:localeCache})){
            throw Error("PWA_PURGE_LOCALE_COLLISION: pre-purge fetch repopulated the locale cache");
          }
          await new Promise(resolve=>setTimeout(resolve,20));
        } while(Date.now()<deadline);
        if(await caches.match(stale,{cacheName:localeCache}))throw Error("Stale cached locale survived");
        if(!(await caches.match(stale,{cacheName:scopeMarker})))throw Error("Other cache lost");
        if(sessionStorage.getItem(scopeMarker)!=="keep")throw Error("Session marker lost");
      },{localeCache,probe,stale,scopeMarker});
      assert.deepEqual(await tab.evaluate(probe=>fetch(probe).then(r=>r.json()),probe),
        {marker:"after-purge"});
      await tab.waitForFunction(async ({localeCache,probe})=>{
        const entry=await caches.match(probe,{cacheName:localeCache});
        return (await entry?.json())?.marker==="after-purge";
      },{localeCache,probe});
      assert.equal(networkCalls,2);
      console.log("PWA_PURGE_LOCALE_COLLISION_PASS");
    } finally {
      release.resolve();
      await race.close();
    }
  });
  // These checks use their own browser contexts and close them in finally.
  // Preserve every failure without blocking unrelated evidence; shared-cache updates below stay sequential.
  isolatedReviewStage = true;
  await check("Legacy maintenance stays guarded and emergency Settings purges only downloaded data", async () => {
    const isolated=await browser.newContext({serviceWorkers:"allow"});
    await isolated.route("**/*", route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    try {
      const first=await isolated.newPage();
      await first.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
      await first.waitForFunction(()=>Boolean(navigator.serviceWorker.controller),null,{timeout:20000});
      const second=await isolated.newPage();
      await second.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
      await second.waitForFunction(()=>Boolean(navigator.serviceWorker.controller),null,{timeout:20000});
      const keys=["efhc-serwist-pages","efhc-serwist-assets",
        "efhc-serwist-locale","efhc-serwist-media"];
      await first.evaluate(async names=>{
        localStorage.setItem("efhc-public-cache-clear-proof","preserved");
        for(const [index,name] of names.entries()){
          const cache=await caches.open(name);
          await cache.put("/efhc/public-cache-clear-proof-"+index+".txt",
            new Response("remove-me"));
        }
        const unrelated=await caches.open("another-application-cache");
        await unrelated.put("/outside-public-cache-proof",new Response("keep-me"));
      },keys);
      // The real button creates user activity, not a six-second idle window.
      await second.evaluate(()=>{
        const field=document.createElement("input");
        field.id="efhc-pwa-active-form-proof";
        document.body.appendChild(field);
        field.focus();
      });
      const requestClear=async()=>first.evaluate(async()=>{
        const active=navigator.serviceWorker.controller;
        if(!active)throw Error("Missing active Serwist worker");
        const channel=new MessageChannel();
        const message=new Promise((resolve,reject)=>{
          const timeout=setTimeout(()=>reject(Error("Runtime purge reply timeout")),9000);
          channel.port1.onmessage=event=>{
            clearTimeout(timeout);channel.port1.close();resolve(event.data);
          };
        });
        active.postMessage({type:"EFHC_PWA_CLEAR_PUBLIC_CACHE"},[channel.port2]);
        return await message;
      });
      const blocked=await requestClear();
      assert.equal(blocked.status,"busy",
        "Active editor in another scoped tab must block manual cleanup");
      await second.evaluate(
        ()=>document.getElementById("efhc-pwa-active-form-proof")?.remove());
      // Immediate manual click must work without waiting for upgrade idleness.
      await first.evaluate(()=>document.dispatchEvent(
        new PointerEvent("pointerdown",{bubbles:true})));
      const cleared=await requestClear();
      if(cleared.status!=="cleared"){
        const remaining=await first.evaluate(async names=>{
          const current=await caches.keys();
          return await Promise.all(names.map(async (name,index)=>({
            name,present:current.includes(name),
            seeded:Boolean(await caches.match(
              "/efhc/public-cache-clear-proof-"+index+".txt",{cacheName:name})),
          })));
        },keys);
        console.log("PWA_LEGACY_CLEAR_DIAGNOSTIC",JSON.stringify({
          status:cleared.status,safe:cleared.safe??null,count:cleared.count??null,remaining,
        }));
      }
      assert.equal(cleared.status,"cleared");
      assert.equal(cleared.count,keys.length,
        "Only the four Serwist runtime buckets should be removed");
      const retention=await first.evaluate(async names=>{
        const remaining=[];
        for(const [index,name] of names.entries()){
          const cache=await caches.open(name);
          remaining.push(Boolean(await cache.match(
            "/efhc/public-cache-clear-proof-"+index+".txt")));
        }
        const foreign=await caches.open("another-application-cache");
        let offlineShell=false;
        for(const name of await caches.keys()){
          if(names.includes(name))continue;
          const cache=await caches.open(name);
          const requests=await cache.keys();
          if(requests.some(request=>
            new URL(request.url).pathname==="/efhc/offline.html"))
            offlineShell=true;
        }
        return {
          remaining,
          foreign:Boolean(await foreign.match("/outside-public-cache-proof")),
          owner:localStorage.getItem("efhc-public-cache-clear-proof"),
          offlineShell,
        };
      },keys);
      assert.deepEqual(retention.remaining,[false,false,false,false]);
      assert.equal(retention.foreign,true,"Other application caches must survive");
      assert.equal(retention.owner,"preserved","Owner data must survive manual purge");
      assert.equal(retention.offlineShell,true,"Serwist offline precache must survive");
      console.log("PWA_SERWIST_PUBLIC_CLEAR_PASS",JSON.stringify({blocked,cleared,retention}));
      // E2E acceptance must click the actual Settings button, not just send
      // a synthetic worker message. The pointer event must not produce busy.
      await first.goto(base+"web-profile/",{waitUntil:"domcontentloaded",timeout:30000});
      const settingsOwner = "0000000042";
      // Seed the same owner before reload and allow the real app to hydrate
      // its normal preferences and a nonempty display snapshot together.
      await first.evaluate(({owner,ownerCacheKey,settingsKey}) => {
        const snapshot = JSON.stringify({owner,entries:[{
          key:["ranks",owner,"emergency-cache-fixture"],
          data:{fixture:"downloaded-display"},updatedAt:Date.now(),
        }]});
        const initialSettings = JSON.stringify({...JSON.parse(sessionStorage.getItem(settingsKey)||"{}"),
          settings_owner:owner,interface_settings_version:4,reduce_motion:false});
        sessionStorage.setItem("efhc:resolved-display-owner",JSON.stringify({global_id:owner,principal:"browser"}));
        sessionStorage.setItem(ownerCacheKey,snapshot);
        localStorage.setItem(ownerCacheKey+":"+owner,snapshot);
        sessionStorage.setItem(settingsKey,initialSettings);
        localStorage.setItem(settingsKey+":"+owner,initialSettings);
      },{owner:settingsOwner,ownerCacheKey,settingsKey});
      await first.reload({waitUntil:"domcontentloaded",timeout:30000});
      await first.locator('[data-profile-settings-entry="interface-card"]')
        .waitFor({state:"visible",timeout:20000});
      const tabs = first.locator("[data-profile-primary-navigation]");
      const tabPaint = await tabs.evaluate((element) => {
        const group = getComputedStyle(element);
        return {
          groupBorder: group.borderTopWidth,
          buttons: Array.from(element.querySelectorAll("button"), (button) => {
            const style = getComputedStyle(button);
            return {border: style.borderTopWidth, edge: style.borderTopColor, shadow: style.boxShadow,
              height: style.height, radius: style.borderTopLeftRadius, color: style.color,
              background: style.backgroundColor, image: style.backgroundImage};
          }),
        };
      });
      assert.equal(tabPaint.groupBorder, "0px", "Profile tabs must not have a group frame");
      assert.equal(tabPaint.buttons.length, 4);
      const profileTheme=await first.evaluate(()=>document.documentElement.dataset.colorThemeId);
      const profileShade=await tabs.evaluate((element,shade)=>{
        const probe=document.createElement("span");
        probe.style.setProperty("background-color",shade,"important");
        if(!probe.style.backgroundColor)throw new Error("Invalid independent color "+shade);
        element.append(probe);
        try{return getComputedStyle(probe).backgroundColor;}finally{probe.remove();}
      },userNeutralShade(profileTheme,5,100));
      for(const button of tabPaint.buttons)assert.deepEqual([button.background,button.image],[profileShade,"none"],
        "Every Profile tab uses the approved opaque five-percent palette backing");
      assert.ok(tabPaint.buttons.every(({border}) => border === "1px"),
        "Active and inactive Profile tabs must have the same border thickness");
      assert.equal(tabPaint.buttons[0].shadow, "none", "Active tab must not add an inset stroke");
      assert.notEqual(tabPaint.buttons[0].edge, tabPaint.buttons[1].edge,
        "Brightness must distinguish the active Profile tab");

      const balanceTab=first.locator('[data-profile-tab="history"]');
      await balanceTab.click();
      await first.locator('#profilePage[data-profile-active-tab="history"]').waitFor({state:"attached"});
      const balancePaint=await balanceTab.evaluate(element=>{
        const css=getComputedStyle(element);
        return [css.backgroundColor,css.backgroundImage,css.borderTopColor,css.boxShadow];
      });
      assert.deepEqual(balancePaint,[profileShade,"none",tabPaint.buttons[0].edge,"none"],
        "Balance selection keeps the same five-percent backing and brighter single outline");
      await first.locator('[data-profile-tab="profile"]').click();
      await first.locator('[data-profile-settings-entry="interface-card"]').click();
      const settings = first.locator('[data-modal-reference-layout="settings"]');
      const dismiss = settings.locator(".efhc-modal-close");
      assert.equal((await dismiss.textContent()).trim(), "×");
      assert.ok(await dismiss.getAttribute("aria-label"), "The close icon needs an accessible name");
      const closePaint = await dismiss.evaluate((element) => {
        const style = getComputedStyle(element);
        return {width: style.width, height: style.height, radius: style.borderTopLeftRadius};
      });
      assert.equal(closePaint.width, closePaint.height);
      assert.equal(closePaint.radius, "50%", "Settings close button must be round");
      const settingsHeader = settings.locator('[data-modal-drag-handle="true"]');
      const headerPaint = await settingsHeader.evaluate((element) => {
        const style = getComputedStyle(element);
        return [style.backgroundColor, style.backgroundImage, style.borderBottomWidth];
      });
      assert.deepEqual(headerPaint, ["rgba(0, 0, 0, 0)", "none", "0px"],
        "The Settings heading must have no separate plate or divider");
      const maintenance = first.locator('[data-profile-settings-maintenance="visible"]');
      const clearButton = maintenance.locator('[data-pwa-clear-public-cache="true"]');
      assert.equal(await maintenance.locator("summary").count(), 0,
        "Maintenance must no longer require opening a disclosure");
      assert.equal(await maintenance.getByRole("button").count(), 1,
        "Settings must expose the clear button as its only maintenance control");
      await clearButton.waitFor({state:"visible"});
      const checkSettingsButtons = async (reference) => {
        const values = await settings.locator('[data-efhc-ordinary-action="true"]').evaluateAll(nodes => nodes.map(node => {
          const css=getComputedStyle(node);
          const label=node.querySelector('[data-settings-action-label]');
          return {
            active:node.getAttribute("aria-pressed")==="true",
            border:css.borderTopWidth, edge:css.borderTopColor, color:css.color,
            background:css.backgroundColor, shadow:css.boxShadow, radius:css.borderTopLeftRadius,
            height:css.height, width:css.width,
            overflow: Boolean(label && label.scrollWidth>label.clientWidth+1),
          };
        }));
        assert.equal(values.length,5,"Four Settings toggles plus Clear");
        for (const row of values) {
          const tab=reference[row.active ? 0 : 1];
          assert.deepEqual([row.border,row.color,row.edge,row.radius,row.height],
            [tab.border,tab.color,tab.edge,tab.radius,tab.height],JSON.stringify(row));
          assert.equal(row.background,profileShade,"Settings ordinary controls keep the same approved five-percent material");
          assert.equal(row.shadow,"none");
          assert.equal(row.width,values[0].width,"Aligned action widths");
          assert.equal(row.overflow,false,"The action label must fit on one line");
        }
      };
      await checkSettingsButtons(tabPaint.buttons);
      const originalSettingsViewport=first.viewportSize();
      if (originalSettingsViewport && originalSettingsViewport.width>320) {
        await first.setViewportSize({...originalSettingsViewport,width:320});
        await checkSettingsButtons(tabPaint.buttons);
        await first.setViewportSize(originalSettingsViewport);
      }
      assert.equal(await maintenance.getByRole("heading").count(), 0,
        "Do not show an extra maintenance heading");
      await first.evaluate(async()=>{
        const cache=await caches.open("efhc-serwist-pages");
        await cache.put("/efhc/pwa-button-clear-proof.txt",
          new Response("remove-me"));
      });
      // A peer copy must not be destroyed by the full reset. After it
      // closes, click the actual button again without closing this document.
      await clearButton.click();
      const otherWindowNotice=maintenance.locator('[role="status"][data-pwa-reset-outcome="other-window"][data-user-feedback-kind="error"]');
      await otherWindowNotice.waitFor({state:"visible"});
      assert.ok((await otherWindowNotice.textContent()).trim(),"Peer refusal must tell the user what to do");
      assert.equal(await first.evaluate(async()=>Boolean(await (await caches.open("efhc-serwist-pages")).match("/efhc/pwa-button-clear-proof.txt"))),true);
      await second.close();
      const reduceMotion=settings.locator('[data-setting="reduce_motion"]');
      await reduceMotion.click();
      await first.waitForFunction(({key,owner})=>JSON.parse(localStorage.getItem(key+":"+owner)||"null")?.reduce_motion===true,
        {key:settingsKey,owner:settingsOwner});
      await first.evaluate(({owner,ownerCacheKey})=>{
        sessionStorage.setItem("efhc:resolved-display-owner",JSON.stringify({global_id:owner,principal:"browser"}));
        localStorage.setItem("efhc.demo.guest.resume","local_efhc_test_marker_not_a_real_resume");
        sessionStorage.setItem("efhc.reset.test.transient","delete");
        localStorage.setItem("efhc.reset.test.transient","delete");
        localStorage.setItem("foreign-app.reset-proof","keep");
      },{owner:settingsOwner,ownerCacheKey});
      await first.addInitScript(key=>{
        if (!new URL(location.href).searchParams.has("efhc-reset")) return;
        window.__efhcResetProof={
          identity:JSON.parse(sessionStorage.getItem("efhc:resolved-display-owner")||"null")?.global_id,
          resume:localStorage.getItem("efhc.demo.guest.resume"),
          local:localStorage.getItem("efhc.reset.test.transient"),
          session:sessionStorage.getItem("efhc.reset.test.transient"),
          foreign:localStorage.getItem("foreign-app.reset-proof"),
          settings:JSON.parse(sessionStorage.getItem(key)||"null")?.reduce_motion,
          navigation:performance.timeOrigin,
        };
      },settingsKey);
      const before=await first.evaluate(()=>performance.timeOrigin);
      await clearButton.click();
      await first.waitForURL(url=>url.pathname==="/efhc/" && url.searchParams.has("efhc-reset"),{timeout:30000});
      const proof=await first.evaluate(()=>window.__efhcResetProof);
      assert.ok(proof.navigation>before,"Full reset must create a new document");
      assert.equal(proof.identity,settingsOwner);
      assert.equal(proof.resume,"local_efhc_test_marker_not_a_real_resume");
      assert.equal(proof.local,null); assert.equal(proof.session,null);
      assert.equal(proof.foreign,"keep");
      assert.equal(proof.settings,false,"Full reset restores defaults");
      await first.waitForFunction(async build=>{
        const registration=await navigator.serviceWorker.getRegistration();
        const cfg=await (await fetch("/efhc/pwa-build.json",{cache:"no-store"})).json();
        return Boolean(registration?.active && navigator.serviceWorker.controller) &&
          cfg.build_id===build && document.querySelector('meta[name="efhc-build-id"]')?.content===build;
      },exportConfig.build_id,{timeout:30000});
      console.log("PWA_SERWIST_SETTINGS_BUTTON_PASS");

    } finally { await isolated.close(); }
  });
  await check("Shop phone keeps Profile and the footer arrow works by tap and keyboard without changing the URL", async () => {
    const isolated=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,serviceWorkers:"block"});
    try {
      await isolated.route("**/*", route => new URL(route.request().url()).origin === origin
        ? route.continue() : route.abort());
      const page=await isolated.newPage();
      await page.goto(base+"shop/?method=EFHC",{waitUntil:"domcontentloaded"});
      const language=page.locator(".efhc-shop-site_language-picker button[aria-haspopup='listbox']");
      await language.click();
      await page.getByRole("option",{name:"Русский",exact:true}).click();
      await page.getByRole("tab",{name:"Профиль",exact:true}).waitFor({state:"visible"});
      assert.equal(await page.locator(".efhc-shop-site_header a:is([href$='/shop/profile/'],[href$='/shop/profile'])").count(),0);
      const currency=page.getByRole("button",{name:"Валюта магазина",exact:true});
      const waitCurrency=async(expected,stage)=>{
        try {
          await page.waitForFunction(value=>new URLSearchParams(location.search).get("method")===value &&
            document.querySelector(".efhc-shop-currency-select")?.value===value,expected);
        } catch (error) {
          const observed=await page.evaluate(()=>({method:new URLSearchParams(location.search).get("method"),
            selected:document.querySelector(".efhc-shop-currency-select")?.value??null,path:location.pathname}));
          throw Error(`Shop currency ${stage}: expected ${expected}, observed ${JSON.stringify(observed)}; ${String(error)}`);
        }
      };
      await waitCurrency("TON","fresh entrance");
      assert.equal(await currency.getAttribute("value"),"TON","Fresh Shop ignores a technical external currency query");
      const triggerFrame=await currency.evaluate(el=>{const style=getComputedStyle(el);return [style.borderTopWidth,style.borderTopColor,style.borderTopLeftRadius];});
      const navGeometry=await page.locator('[data-shop-nav-layout="compact-row"]').evaluate(nav=>{
        const bounds=nav.getBoundingClientRect();
        const controls=[...nav.querySelectorAll('[role="tab"],[data-shop-currency-trigger]')].map(node=>node.getBoundingClientRect());
        return {count:controls.length,oneRow:Math.max(...controls.map(rect=>rect.top))-Math.min(...controls.map(rect=>rect.top))<=2,
          fits:controls.every(rect=>rect.left>=bounds.left-1&&rect.right<=bounds.right+1)};
      });
      assert.deepEqual(navGeometry,{count:3,oneRow:true,fits:true});
      await currency.click();
      const currencyDialog=page.getByRole("dialog",{name:"Валюта магазина",exact:true});
      await currencyDialog.waitFor({state:"visible"});
      assert.deepEqual(await currencyDialog.locator("[data-shop-currency-choice] > span:first-child").allTextContents(),["GRAM","USDT","EFHC"]);
      assert.equal(await currencyDialog.getByRole("button",{name:"GRAM",exact:true}).getAttribute("aria-pressed"),"true");
      const currencyGeometry=await currencyDialog.evaluate(el=>{const r=el.getBoundingClientRect();return {x:Math.abs(r.left+r.width/2-innerWidth/2),y:Math.abs(r.top+r.height/2-innerHeight/2),inside:r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight};});
      assert.ok(currencyGeometry.inside&&currencyGeometry.x<=2&&currencyGeometry.y<=2,JSON.stringify(currencyGeometry));
      assert.deepEqual(await currency.evaluate(el=>{const style=getComputedStyle(el);return [style.borderTopWidth,style.borderTopColor,style.borderTopLeftRadius];}),triggerFrame,"Currency trigger frame stays static");
      await currencyDialog.getByRole("button",{name:"USDT",exact:true}).click();
      await currencyDialog.waitFor({state:"hidden"});
      await waitCurrency("USDT","explicit choice");
      assert.match(await page.locator("#packages p").first().innerText(),/Выберите номинал\./);
      assert.doesNotMatch(await page.locator("#packages").innerText(),/Admin\s*→/);
      assert.equal(await page.locator(".efhc-shop-landing_security").count(),0);
      assert.equal(await page.locator("#vip .efhc-shop-catalog-heading-copy p").count(),0);
      assert.equal(await page.locator("#vip img[alt='EFHC VIP NFT 0000']").count(),1);
      const footer=page.locator(".efhc-shop-site_footer");
      assert.match(await footer.innerText(),/^EFHC · Energy For Humanity Coin\s+↑$/);
      const arrow=footer.getByRole("button",{name:"Наверх",exact:true});
      assert.equal((await arrow.innerText()).trim(),"↑");
      const padding=await footer.evaluate(el=>Number.parseFloat(getComputedStyle(el).paddingInlineStart));
      assert.ok(padding>=14,JSON.stringify(padding));
      await page.emulateMedia({reducedMotion:"reduce"});
      assert.equal(await page.evaluate(()=>getComputedStyle(document.documentElement).scrollBehavior),"auto");
      const originalUrl=page.url();
      for(const method of ["tap","keyboard"]){
        await arrow.scrollIntoViewIfNeeded();
        assert.ok(await page.evaluate(()=>scrollY>100),"Footer must begin below the phone fold");
        if(method==="tap") await arrow.tap();
        else { await arrow.focus(); await arrow.press("Enter"); }
        try { await page.waitForFunction(()=>scrollY<2 &&
          document.querySelector(".efhc-shop-site_header").getBoundingClientRect().top<2); }
        catch (error) { throw Error(`Shop footer return by ${method}: ${String(error)}`); }
        assert.equal(page.url(),originalUrl,"Scrolling cannot change checkout URL fragments");
        assert.equal(await page.evaluate(()=>document.activeElement?.id),"top");
      }
      assert.equal(await page.locator("#top.efhc-shop-site").count(),1);
      await page.getByRole("tab",{name:"Профиль",exact:true}).click();
      await page.waitForURL(url => /\/shop\/profile\/?$/.test(url.pathname));
      await page.locator("#profileTitle").waitFor({state:"visible"});
      await page.locator("#ordersTitle").waitFor({state:"visible"});
      assert.equal(await page.getByRole("tab",{name:"Мои заказы",exact:true}).count(),0,"Orders are inline, not another navigation tab");
      assert.equal(await page.locator(".efhc-shop-landing_account").count(),0,"Profile does not duplicate the catalog account summary");
      assert.equal(await page.locator('[data-shop-profile-orders="inline"]').evaluate(el=>
        Boolean(el.querySelector("#profileTitle").compareDocumentPosition(el.querySelector("#ordersTitle")) & Node.DOCUMENT_POSITION_FOLLOWING)),true);
      await waitCurrency("USDT","Profile navigation");
      assert.equal(await currency.getAttribute("value"),"USDT","Explicit choice survives opening Profile");
      assert.equal((await currency.locator("span").first().innerText()).trim(),"USDT","Selected currency stays visible after opening Profile");
      await page.getByRole("tab",{name:"Магазин",exact:true}).click();
      await page.waitForURL(url => /\/shop\/?$/.test(url.pathname));
      await waitCurrency("USDT","return to Shop");
      await page.reload({waitUntil:"domcontentloaded"});
      await waitCurrency("USDT","reload");
      await page.getByRole("tab",{name:"Профиль",exact:true}).click();
      await page.waitForURL(url => /\/shop\/profile\/?$/.test(url.pathname));
      await page.locator("#profileTitle").waitFor({state:"visible"});
      await page.locator("#ordersTitle").waitFor({state:"visible"});
      // Checkout metadata may be restored asynchronously after navigation.
      // Prove both the canonical route and the preserved Next history entry.
      await page.waitForFunction(() => new URLSearchParams(location.search).has("method"));
      assert.match(new URL(page.url()).pathname,/\/shop\/profile\/?$/);
      assert.equal(await page.evaluate(() => history.state?.__N), true,
        "Checkout URL cleanup must preserve Next router history metadata");
      assert.equal(new URL(page.url()).searchParams.has("token"),false);
      assert.equal(await page.getByRole("tab",{name:"Профиль",exact:true}).getAttribute("aria-selected"),"true");
      await page.goto(base+"shop/orders/",{waitUntil:"domcontentloaded"});
      await page.locator("#profileTitle").waitFor({state:"visible"});
      await page.locator("#ordersTitle").waitFor({state:"visible"});
      assert.equal(await page.getByRole("tab",{name:"Мои заказы",exact:true}).count(),0,"Legacy Orders bookmark renders the same unified profile");
      console.log("SHOP_CANONICAL_PROFILE_AND_FOOTER_ARROW_PASS",JSON.stringify({padding}));
    } finally { await isolated.close(); }
  });
  await check("Shop 2 uses its public link in a new tab without changing the signed Shop",async()=>{
    const isolated=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,serviceWorkers:"block"});
    const shopUrl="https://shop.example/efhc/browser-shop/";
    const writes=[];
    try {
      await isolated.route("**/*",route=>{
        const req=route.request(), u=new URL(req.url());
        if(!["GET","HEAD","OPTIONS"].includes(req.method())){
          if(u.pathname!=="/api/staging/guest") writes.push(req.method()+" "+u.pathname);
          return route.abort();
        }
        if(u.href===shopUrl) return route.fulfill({status:200,contentType:"text/html",body:"<h1>Shop 2 storefront fixture</h1>"});
        if(/\/(?:api\/)?hub\/links\/?$/.test(u.pathname)){
          const headers={"access-control-allow-origin":origin,"access-control-allow-credentials":"true",
            "access-control-allow-methods":"GET,OPTIONS","access-control-allow-headers":req.headers()["access-control-request-headers"]||"*"};
          if(req.method()==="OPTIONS") return route.fulfill({status:204,headers});
          return route.fulfill({status:200,headers,json:[
            {id:1,code:"efhc_buy",title:"Shop",url:"/hub/efhc-handoff",target_kind:"external_url",open_mode:"external_browser",sort_order:10,is_active:true},
            {id:5,code:"shop_2_fixture",title:"Shop 2",url:shopUrl,target_kind:"external_url",open_mode:"external_browser",sort_order:50,is_active:true},
          ]});
        }
        return u.origin===origin ? route.continue() : route.abort();
      });
      const page=await isolated.newPage();
      await page.goto(base+"hub/",{waitUntil:"domcontentloaded"});
      const direct=page.getByRole("link",{name:"Shop 2",exact:true});
      await direct.waitFor({state:"visible"});
      assert.equal(await direct.getAttribute("href"),shopUrl);
      assert.equal(await direct.getAttribute("target"),"_blank");
      assert.equal(await page.locator('button[data-hub-link-code="efhc_buy"]').count(),1);
      const before=page.url();
      const opened=isolated.waitForEvent("page");
      await direct.tap();
      const tab=await opened;
      await tab.getByRole("heading",{name:"Shop 2 storefront fixture"}).waitFor();
      assert.equal(tab.url(),shopUrl);
      await tab.close();
      assert.equal(page.url(),before);
      assert.equal(await direct.isVisible(),true);
      assert.deepEqual(writes,[]);
      console.log("HUB_SHOP2_NATIVE_NEW_TAB_PASS");
    } finally { await isolated.close(); }
  });

  await check("Shop checkout perimeters match in both themes with a borderless keyboard-accessible close",async()=>{
    const isolated=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,serviceWorkers:"block"});
    const observations=[];
    try {
      const writes=[];
      let blockedGuestBootstraps=0;
      const handoff="synthetic-pwa-shop-handoff", scope="synthetic-pwa-shop-scope", globalId="8000007351";
      let exchanges=0;
      const profile={global_id:globalId,wallets:[],orders:[],access_mode:"telegram_handoff",profile_mode:"web_profile",
        bot_open_url:null,wallet_sync_url:null,telegram_sync_url:null,intent_history:[]};
      const bootstrap={mode:"handoff_bound",tg_linked:true,global_id:globalId,wallet_linked:false,
        active_wallet_address:null,wallets:[],wallet_sync_required:false,bot_open_url:null,telegram_sync_url:null,
        wallet_sync_url:null,storefront_mode:"browser_shop_mvp",access_mode:"telegram_handoff",
        future_game_entry_enabled:false,available_modules:["catalog","checkout"],flow_truth:null,active_payment:null,intent_history:[]};
      const vipItem=(sku,item_type,title,status="live",price="100.00")=>({
        sku,item_type,title,status,description:null,ton_enabled:true,usdt_enabled:true,
        methods:{TON:{price},USDT:{price:"150.00"}},action_mode:"checkout",delivery_mode:"manual",
      });
      await isolated.route("**/*",route=>{
        const request=route.request();
        const u=new URL(request.url());
        const shopPath=/\/(?:api\/)?shopfront\/([^?]+)\/?$/.exec(u.pathname);
        const headers={"access-control-allow-origin":origin,"access-control-allow-credentials":"true",
          "access-control-allow-methods":"GET,POST,OPTIONS",
          "access-control-allow-headers":request.headers()["access-control-request-headers"]||"X-EFHC-Handoff, Content-Type"};
        if(shopPath && request.method()==="OPTIONS")return route.fulfill({status:204,headers});
        if(shopPath && request.method()==="POST" && u.pathname.endsWith("/shopfront/session/exchange")){
          const h=request.headers();
          assert.equal(exchanges,0,"Only one synthetic authenticated exchange");
          assert.equal(h["x-efhc-handoff"],handoff);
          assert.ok(!h.authorization && !h["x-efhc-test-csrf"],"Handoff is not a native account credential");
          exchanges++;
          return route.fulfill({status:200,headers,json:{token:scope,global_id:globalId,expires_at:new Date(Date.now()+900000).toISOString()}});
        }
        if(!["GET","HEAD","OPTIONS"].includes(request.method())){
          // Public TEST guest bootstrap is unrelated to checkout. Still abort it.
          if(request.method()==="POST" && u.pathname==="/api/staging/guest") blockedGuestBootstraps++;
          else writes.push(`${request.method()} ${u.pathname}`);
          return route.abort();
        }
        if(shopPath){
          const h=request.headers();
          assert.equal(request.method(),"GET","Fixture serves read-only scoped shop data");
          assert.equal(exchanges,1);
          assert.equal(h["x-efhc-handoff"],scope);
          assert.ok(!h.authorization && !h["x-efhc-test-csrf"],"Scoped reads must not use native credentials");
          if(u.pathname.endsWith("/shopfront/profile"))return route.fulfill({status:200,headers,json:profile});
          if(u.pathname.endsWith("/shopfront/bootstrap"))return route.fulfill({status:200,headers,json:bootstrap});
          if(!u.pathname.endsWith("/shopfront/catalog"))return route.abort();
          return route.fulfill({status:200,headers,json:{items:[{
            sku:"EFHC_PACKAGE_10",title:"10 EFHCm",description:null,item_type:"EFHC_PACKAGE",
            ton_enabled:true,usdt_enabled:true,methods:{TON:{price:"2.00"},USDT:{price:"3.00"}},
            status:"live",action_mode:"checkout",delivery_mode:"bank_credit",quantity_efhc:"10.00000000",sort_order:10,
          },
            {sku:"EFHC_PACKAGE_CUSTOM",title:"Custom",description:null,item_type:"EFHC_PACKAGE",status:"live",
              ton_enabled:true,usdt_enabled:true,methods:{TON:{price:"0.01"},USDT:{price:"0.30"}},
              action_mode:"checkout",delivery_mode:"bank_credit"},
            vipItem("EFHC_VIP_NFT_ANY","NFT_VIP","VIP Any"),
            vipItem("EFHC_VIP_NFT_SELECTED_PRICE","NFT_VIP_SELECTED_PRICE","VIP Selected"),
            vipItem("EFHC_VIP_NFT_NUMBER_0004","NFT_VIP_NUMBER","VIP #0004"),
            vipItem("EFHC_VIP_NFT_NUMBER_0012","NFT_VIP_NUMBER","VIP #0012"),
            vipItem("EFHC_VIP_NFT_NUMBER_0020","NFT_VIP_NUMBER","VIP #0020","sold"),
            vipItem("EFHC_VIP_NFT_NUMBER_0030","NFT_VIP_NUMBER","VIP #0030","live","0.00"),
          ]}});
        }
        return u.origin===origin ? route.continue() : route.abort();
      });
      const page=await isolated.newPage();
      await page.goto(base+"shop/#token="+handoff,{waitUntil:"domcontentloaded"});
      const product=page.locator('button[data-browser-shop-package-slot="10"]');
      const modal=page.locator(".efhc-shop-checkout-modal");
      const anyVip=page.locator('[data-shop-vip-buy="any"]');
      const selectedVip=page.locator('[data-shop-vip-buy="selected"]');
      const indicator=selectedVip.locator("[data-shop-vip-selection]");
      const buyAction=".efhc-shop-product-buy-action";
      await product.locator(buyAction).waitFor({state:"visible"});
      await page.waitForFunction(()=>["any","selected"].every(mode=>{const b=document.querySelector('[data-shop-vip-buy="'+mode+'"]');return b && !b.disabled;}));
      assert.equal(exchanges,1);
      const dimensions=async()=>page.locator(".efhc-shop-vip-modes").evaluate(root=>{
        const any=root.querySelector('[data-shop-vip-buy="any"]').getBoundingClientRect();
        const selected=root.querySelector('[data-shop-vip-buy="selected"]').getBoundingClientRect();
        const badge=root.querySelector('[data-shop-vip-buy="selected"] .efhc-shop-product-buy-action').getBoundingClientRect();
        const number=root.querySelector("[data-shop-vip-selection]").getBoundingClientRect();
        return {widthDelta:Math.abs(any.width-selected.width),heightDelta:Math.abs(any.height-selected.height),
          rowDelta:Math.abs((badge.top+badge.bottom-number.top-number.bottom)/2),sameRow:number.right<badge.left};
      });
      const checkGeometry=async()=> {
        const d=await dimensions();
        assert.ok(d.widthDelta<1 && d.heightDelta<1 && d.rowDelta<1 && d.sameRow,JSON.stringify(d));
      };
      const checkFrameOnly=async activate=>{
        await selectedVip.scrollIntoViewIfNeeded();
        const before=await page.evaluate(()=>[scrollX,scrollY,location.href]);
        const bg=await selectedVip.evaluate(el=>getComputedStyle(el).background);
        await activate();
        await page.locator('[data-shop-vip-frame="true"]').waitFor({state:"attached"});
        const flash=await selectedVip.evaluate(el=>({background:getComputedStyle(el).background,
          animation:getComputedStyle(el).animationName}));
        assert.equal(flash.background,bg,"Before a number is selected, highlight only the frame");
        assert.notEqual(flash.animation,"none");
        await page.locator('[data-shop-vip-frame="false"]').waitFor({state:"attached"});
        assert.deepEqual(await page.evaluate(()=>[scrollX,scrollY,location.href]),before);
        assert.equal(await indicator.textContent(),"—");
        assert.equal(await modal.count(),0);
      };
      for(const theme of ["dark","light"]){
        await page.locator('html[data-shop-theme="'+theme+'"]').waitFor({state:"attached"});
        for(const card of [product,page.locator('[data-browser-shop-package-slot="exchange"]'),anyVip,selectedVip]){
          const style=await card.locator(buyAction).evaluate(el=>{
            const css=getComputedStyle(el);
            const card=el.closest("button");
            const cardCss=getComputedStyle(card);
            return {border:css.borderTopColor,card:cardCss.borderTopColor,style:css.borderTopStyle,
              background:css.backgroundColor,color:css.color,muted:cardCss.getPropertyValue("--shop-muted").trim(),
              onlyCard:el.tagName==="SPAN" && !el.hasAttribute("tabindex") && !el.hasAttribute("role") &&
                !card.querySelector("button,a,[role=button],[tabindex]")};
          });
          assert.equal(style.border,style.card,JSON.stringify({theme,style}));
          assert.equal(style.style,"solid");
          assert.equal(style.background,"rgba(0, 0, 0, 0)");
          assert.equal(style.onlyCard,true);
          assert.equal(style.color,theme==="dark"?"rgb(255, 255, 255)":"rgb(0, 0, 0)");
        }
        const foreground=theme==="dark"?"rgb(255, 255, 255)":"rgb(0, 0, 0)";
        const disabledNumber=page.getByRole("option",{name:"0030",exact:true});
        assert.equal(await disabledNumber.isDisabled(),true);
        assert.deepEqual(await disabledNumber.evaluate(el=>{
          const style=getComputedStyle(el);
          return [style.color,style.opacity];
        }),[foreground,"1"]);
        await checkGeometry();
        assert.equal(await selectedVip.isEnabled(),true);
        await checkFrameOnly(()=>selectedVip.locator(".efhc-shop-product-copy strong").tap());
        await checkFrameOnly(()=>selectedVip.press("Enter"));
        await page.setViewportSize({width:1280,height:900});
        await checkGeometry();
        await page.setViewportSize({width:390,height:844});
        await product.locator(".efhc-shop-product-buy-action").tap();
        await modal.waitFor({state:"visible"});
        const checkoutTextColors=await modal.evaluate(el=>[...el.querySelectorAll(
          "#checkoutSummary :is(small,strong), .efhc-browser-shop-presign :is(small,span,strong,p)"
        )].filter(node=>node.textContent?.trim() && node.getClientRects().length)
          .map(node=>getComputedStyle(node).color));
        assert.ok(checkoutTextColors.length>=4 && checkoutTextColors.every(color=>color===foreground),
          JSON.stringify({theme,checkoutTextColors}));
        const measurements=await modal.evaluate(el=>{
          const outer=getComputedStyle(el);
          const summary=getComputedStyle(el.querySelector("#checkoutSummary"));
          const inner=getComputedStyle(el.querySelector(":scope > .efhc-browser-shop-presign"));
          const button=el.querySelector(":scope > .efhc-shop-modal-close");
          const style=getComputedStyle(button), rect=button.getBoundingClientRect();
          return {outer:outer.borderTopColor,outerWidth:outer.borderTopWidth,
            summary:[summary.borderTopColor,summary.borderBottomColor],
            inner:[inner.borderTopColor,inner.borderRightColor,inner.borderBottomColor,inner.borderLeftColor],
            frame:[style.borderTopStyle,style.borderTopWidth,style.boxShadow,style.backgroundColor],
            target:[rect.width,rect.height]};
        });
        assert.notEqual(measurements.outerWidth,"0px");
        assert.ok(measurements.summary.concat(measurements.inner).every(color=>color===measurements.outer),JSON.stringify(measurements));
        assert.deepEqual(measurements.frame,["none","0px","none","rgba(0, 0, 0, 0)"]);
        assert.ok(measurements.target.every(size=>size>=44),JSON.stringify(measurements));
        const close=modal.locator(".efhc-shop-modal-close");
        await page.waitForFunction(()=>document.activeElement?.matches(".efhc-shop-checkout-modal > .efhc-shop-modal-close"));
        await page.keyboard.press("Tab");
        await page.keyboard.press("Shift+Tab");
        const focus=await close.evaluate(el=>{
          const css=getComputedStyle(el);
          return {active:document.activeElement===el,focusVisible:el.matches(":focus-visible"),
            width:parseFloat(css.outlineWidth),style:css.outlineStyle,
            color:css.outlineColor,backdrop:getComputedStyle(el.closest(".efhc-shop-checkout-modal")).backgroundColor};
        });
        assert.equal(focus.active,true,JSON.stringify({theme,focus}));
        assert.equal(focus.focusVisible,true,JSON.stringify({theme,focus}));
        assert.equal(focus.width,1,"Shop obeys the canonical 1px focus stroke");
        assert.equal(focus.style,"solid",JSON.stringify({theme,focus}));
        const rgb=s=>s.match(/[\d.]+/g).slice(0,3).map(Number);
        const luminance=rgb=>rgb.map(c=>c/255).map(c=>c<=.04045?c/12.92:((c+.055)/1.055)**2.4)
          .reduce((v,c,i)=>v+c*[.2126,.7152,.0722][i],0);
        const levels=[luminance(rgb(focus.color)),luminance(rgb(focus.backdrop))].sort((a,b)=>b-a);
        assert.ok((levels[0]+.05)/(levels[1]+.05)>=3,JSON.stringify({theme,focus}));
        await page.keyboard.press("Enter");
        await modal.waitFor({state:"hidden"});
        observations.push({theme,color:measurements.outer});
        if(theme==="dark")await page.locator("[data-shop-theme-toggle]").tap();
      }
      console.log("SHOP_CHECKOUT_OUTLINE_CLOSE_PASS",JSON.stringify(observations));
      assert.equal(await selectedVip.isEnabled(),true);
      assert.equal(await indicator.textContent(),"—");
      assert.equal(await page.locator(".efhc-shop-number-actions").count(),0);
      const option=number=>page.getByRole("option",{name:number,exact:true});
      assert.equal(await option("0020").count(),0);
      assert.equal(await option("0030").isDisabled(),true);
      await anyVip.locator(buyAction).tap();
      await modal.waitFor({state:"visible"});
      assert.equal(await modal.locator("#checkoutTitle").textContent(),"EFHC VIP NFT");
      const close=async()=>{await modal.locator(".efhc-shop-modal-close").tap();await modal.waitFor({state:"hidden"});};
      await close();
      const beforePickerUrl=page.url();
      const beforePickerSku=new URL(beforePickerUrl).searchParams.get("sku");
      assert.equal(beforePickerSku,"EFHC_VIP_NFT_ANY");
      const handoffStorageKey=await page.evaluate(sku=>Object.keys(sessionStorage)
        .find(key=>sessionStorage.getItem(key)===sku),beforePickerSku);
      assert.ok(handoffStorageKey,"The previous ordinary checkout stores its existing handoff SKU");
      const readHandoffSku=()=>page.evaluate(key=>sessionStorage.getItem(key),handoffStorageKey);
      const expectNumber=async number=>{
        await modal.waitFor({state:"visible"});
        assert.equal(await modal.locator("#checkoutTitle").textContent(),`EFHC VIP NFT #${number}`);
        assert.match(await modal.locator("#checkoutSummary").textContent(),new RegExp(number));
        assert.equal(page.url(),beforePickerUrl,"A pre-payment selection does not persist in the URL");
        assert.equal(await readHandoffSku(),beforePickerSku,"A pre-payment selection does not persist the handoff SKU");
      };
      await option("0004").tap();
      await expectNumber("0004");
      await close();
      assert.equal(await option("0004").getAttribute("aria-selected"),"true");
      assert.equal(await indicator.textContent(),"#0004");
      assert.equal(await selectedVip.isEnabled(),true);
      await selectedVip.locator(".efhc-shop-product-copy strong").tap();
      await expectNumber("0004");
      await close();
      await selectedVip.press("Space");
      await expectNumber("0004");
      await close();
      await option("0012").tap();
      await expectNumber("0012");
      await close();
      assert.equal(await indicator.textContent(),"#0012");
      assert.equal(await option("0004").getAttribute("aria-selected"),"false");
      assert.equal(await option("0012").getAttribute("aria-selected"),"true");
      await page.reload({waitUntil:"domcontentloaded"});
      await option("0012").waitFor({state:"visible"});
      await page.waitForFunction(()=>{const b=document.querySelector('[data-shop-vip-buy="selected"]');return b && !b.disabled;});
      assert.equal(exchanges,1,"Reload must reuse the verified scoped session");
      assert.equal(await indicator.textContent(),"—");
      assert.equal(await selectedVip.isEnabled(),true);
      assert.deepEqual(writes,[],"Shop selection must not issue payment or other writes");
      console.log("SHOP_VIP_SELECTION_AND_BUY_PALETTE_PASS",JSON.stringify({blockedGuestBootstraps}));
      console.log("SHOP_VIP_CARD_GEOMETRY_FRAME_ONLY_PASS");

    } finally { await isolated.close(); }
  });
  await check("Profile language surfaces match in ten themes and account actions use approved copy", async () => {
    const isolated = await browser.newContext({serviceWorkers:"allow", viewport:{width:390,height:900}});
    try {
      const profile = await isolated.newPage();
      await profile.goto(base+"web-profile/",{waitUntil:"domcontentloaded",timeout:30000});
      const locales = ["en","da","nl","fil","fr","de","hi","id","it","ja","ko","ms","pl","pt-PT","pt-BR","ru","es","sw","th","tr","uk","vi"];
      for (let i=1;i<=10;i++){
        const ct = "CT-"+String(i).padStart(2,"0");
        await profile.evaluate(({key,ct}) => {
          const current = JSON.parse(sessionStorage.getItem(key)||"null") || {};
          Object.assign(current, {interface_settings_version:4,lang:"ru",color_theme_id:ct,global_theme_id:ct.slice(3)});
          sessionStorage.setItem(key,JSON.stringify(current));
        },{key:settingsKey,ct});
        await profile.reload({waitUntil:"domcontentloaded",timeout:20000});
        await profile.locator('#profilePage').waitFor({state:"visible",timeout:12000});
        await profile.locator(`[data-theme-page-surface="true"][data-color-theme-id="${ct}"]`).first().waitFor({state:"attached",timeout:10000});
        const trigger = profile.locator('#profilePage .source-profile-language-button');
        const menu = profile.locator('#profilePage .source-profile-language-menu');
        const paint = (locator) => locator.evaluate(el => {
          const css = getComputedStyle(el); return [css.backgroundColor, css.backgroundImage];
        });
        const closed = await paint(trigger);
        await trigger.click();
        await menu.waitFor({state:"visible"});
        assert.deepEqual(await paint(menu), closed, ct+" closed and expanded Profile language surfaces");
        assert.notEqual(closed[0], "rgba(0, 0, 0, 0)", ct+" language surface must have a fill");
        assert.equal(closed[1], "none", ct+" no separate language gradient");
        assert.equal(await trigger.evaluate(el => {
          const css=getComputedStyle(el);
          const token=css.getPropertyValue("--efhc-user-soft-inset").trim();
          if(!token) return false;
          const paint=document.createElement("canvas").getContext("2d");
          paint.fillStyle=token;
          const want=paint.fillStyle;
          paint.fillStyle=css.backgroundColor;
          return want===paint.fillStyle;
        }), true, ct+" language trigger consumes the shared quiet inset");
        const idle=menu.locator('[role="option"]:not([data-active="true"]):not(:hover):not(:focus-visible)').first();
        assert.deepEqual(await paint(idle),["rgba(0, 0, 0, 0)","none"],ct+" idle option uses the menu background");
        assert.deepEqual(await menu.getByRole("option").evaluateAll(options => options.map(option => option.dataset.locale)),
          locales, ct+" shows all 22 app language options in order");
      }
      await profile.mouse.click(4,4);
      await profile.locator("#profilePage .source-profile-language-menu").waitFor({state:"hidden"});
      await profile.locator('[data-profile-settings-entry="interface-card"]').click();
      const settings = profile.locator('[data-modal-reference-layout="settings"]');
      const maintenance = settings.locator('[data-profile-settings-maintenance="visible"]');
      await maintenance.getByText("Очистить кеш", {exact:true}).waitFor({state:"visible"});
      await maintenance.getByRole("button", {name:"Очистить",exact:true}).waitFor({state:"visible"});
      await settings.locator(".efhc-modal-close").click();
      await settings.waitFor({state:"hidden"});
      await profile.locator('[data-provider-entry="profile-footer"]').click();
      const providers = profile.locator('[data-provider-route="account-providers"]');
      await providers.waitFor({state:"visible"});
      assert.equal(await providers.locator(".efhc-account-provider-card").count(),2);
      assert.equal(await providers.getByRole("button",{name:"Подключить",exact:true}).count(),2);
      assert.equal(await providers.getByText("Открыть вход через Telegram",{exact:true}).count(),0);
      const frames = await providers.locator(".efhc-account-provider-card").evaluateAll(cards =>
        cards.map(card=>getComputedStyle(card).borderTopWidth));
      assert.deepEqual(frames, ["1px","1px"], "Provider card frames must be preserved");
      const statusFills = await providers.locator("[data-provider-state]").evaluateAll(nodes =>
        nodes.map(node=>getComputedStyle(node).backgroundColor));
      assert.ok(statusFills.length===2 && statusFills.every(fill=>fill==="rgba(0, 0, 0, 0)"),
        "Provider status text has no separate fill");
      const plates = await providers.locator("[data-provider-row]").evaluateAll(rows =>
        rows.map(row => {
          const style = getComputedStyle(row);
          return [style.backgroundColor, style.backgroundImage, style.boxShadow, style.borderTopWidth];
        }));
      assert.deepEqual(plates, Array(2).fill(["rgba(0, 0, 0, 0)", "none", "none", "0px"]),
        "Provider rows must have no inner plates while the outer cards retain their frames");
      console.log("PROFILE_LANGUAGE_AND_ACCOUNT_VISUAL_PASS");
    } finally { await isolated.close(); }
  });
  isolatedReviewStage = false;
  await check("Serwist A to B atomically swaps critical HTML JS CSS at safe idle", async () => {
    await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
    const workerFile=path.join(root,"sw.js");
    const configFile=path.join(root,"pwa-build.json");
    const originalWorker=await readFile(workerFile,"utf8");
    const originalConfig=await readFile(configFile,"utf8");
    const oldBuildId=JSON.parse(originalConfig).build_id;
    const oldHtml=JSON.parse(originalConfig).precache.filter(url=>url.endsWith(".html"));
    const originals=new Map();
    const newScript="_next/static/efhc-upgrade-staged.js";
    const newCss="_next/static/efhc-upgrade-staged.css";
    const thirdScript="_next/static/efhc-upgrade-third.js";
    const thirdCss="_next/static/efhc-upgrade-third.css";
    const thirdScriptUrl="/efhc/"+thirdScript;
    const thirdCssUrl="/efhc/"+thirdCss;
    const scriptUrl="/efhc/"+newScript;
    const cssUrl="/efhc/"+newCss;
    try {
      for (const url of oldHtml) {
        const filepath=path.join(root,url.slice("/efhc/".length));
        originals.set(filepath,await readFile(filepath,"utf8"));
      }
      await writeFile(path.join(root,newScript),"window.__EFHC_NEW_PWA_ASSET__=true;","utf8");
      await writeFile(path.join(root,newCss),":root{--efhc-upgrade-css-proof:updated}","utf8");
      const rootHtmlPath=path.join(root,"index.html");
      const index=await readFile(rootHtmlPath,"utf8");
      assert.ok(index.includes("</head>"),"Next landing HTML missing head");
      await writeFile(rootHtmlPath,index.replace("</head>",
        `<link rel="stylesheet" href="${cssUrl}"><script defer src="${scriptUrl}"></script></head>`),"utf8");
      // Regenerate the actual release, including new build markers and
      // Serwist's revisioned critical manifest; never text-patch worker JS.
      const {spawnSync}=await import("node:child_process");
      const regenerate=spawnSync("python3",[
        "deployment/pages-tools/fix_pages_assets.py",
        "--directory",root,"--base-path","/efhc",
      ],{encoding:"utf8",env:process.env});
      assert.equal(regenerate.status,0,
        "Second Serwist export failed: "+regenerate.stderr+"\n"+regenerate.stdout);
      const nextConfig=JSON.parse(await readFile(configFile,"utf8"));
      const newBuildId=nextConfig.build_id;
      assert.notEqual(newBuildId,oldBuildId,"second actual export did not change build");
      assert.ok(nextConfig.precache_critical.includes(scriptUrl));
      assert.ok(nextConfig.precache_critical.includes(cssUrl));
      await page.evaluate(() => window.dispatchEvent(new Event("online")));
      await page.waitForFunction(id=>
        document.querySelector('meta[name="efhc-build-id"]')?.content===id &&
        window.__EFHC_NEW_PWA_ASSET__===true,
      newBuildId,{timeout:65000});
      const view=await page.evaluate(async () => ({
        build:document.querySelector('meta[name="efhc-build-id"]')?.content,
        asset:Boolean(window.__EFHC_NEW_PWA_ASSET__),
        css:getComputedStyle(document.documentElement)
          .getPropertyValue("--efhc-upgrade-css-proof").trim(),
        react:Boolean(document.querySelector("#__next")),
        active:(await navigator.serviceWorker.getRegistration())?.active?.state,
        controlled:Boolean(navigator.serviceWorker.controller),
      }));
      assert.equal(view.build,newBuildId,"new HTML build marker did not activate");
      assert.equal(view.asset,true,"successor JS did not run");
      assert.equal(view.css,"updated","successor CSS did not apply");
      assert.equal(view.react,true,"the active React UI vanished");
      assert.equal(view.active,"activated");
      assert.equal(view.controlled,true);
      console.log("PWA_SERWIST_REAL_BUILD_TRANSITION",JSON.stringify(view));
      const successor=await context.newPage();
      try {
        await context.setOffline(true);
        await successor.goto(base,{waitUntil:"domcontentloaded",timeout:25000});
        const offline=await successor.evaluate(() => ({
          build:document.querySelector('meta[name="efhc-build-id"]')?.content,
          js:Boolean(window.__EFHC_NEW_PWA_ASSET__),
          css:getComputedStyle(document.documentElement)
            .getPropertyValue("--efhc-upgrade-css-proof").trim(),
          react:Boolean(document.querySelector("#__next")),
        }));
        assert.deepEqual(offline,{build:newBuildId,js:true,css:"updated",react:true},
          "Offline successor mixed older and newer HTML/JS/CSS");
        console.log("PWA_SERWIST_OFFLINE_SUCCESSOR",JSON.stringify(offline));
      }finally{
        await context.setOffline(false);
        await successor.close();
      }

      // Generate a THIRD real release. B's dynamic JS/CSS are no longer on
      // the HTTP server; a stale B tab must still be able to fetch them from
      // Serwist's protected legacy cache until safe retirement.
      await writeFile(path.join(root,thirdScript),
        "window.__EFHC_THIRD_PWA_ASSET__=true;","utf8");
      await writeFile(path.join(root,thirdCss),
        ":root{--efhc-upgrade-css-proof:third}","utf8");
      const secondIndex=await readFile(rootHtmlPath,"utf8");
      assert.ok(secondIndex.includes(scriptUrl)&&secondIndex.includes(cssUrl),
        "B index missing the staged version assets");
      await writeFile(rootHtmlPath,
        secondIndex.replace(scriptUrl,thirdScriptUrl).replace(cssUrl,thirdCssUrl),"utf8");
      await Promise.all([
        unlink(path.join(root,newScript)),
        unlink(path.join(root,newCss)),
      ]);
      const thirdRegenerate=spawnSync("python3",[
        "deployment/pages-tools/fix_pages_assets.py",
        "--directory",root,"--base-path","/efhc",
      ],{encoding:"utf8",env:process.env});
      assert.equal(thirdRegenerate.status,0,
        "Third Serwist export failed: "+thirdRegenerate.stderr+"\n"+thirdRegenerate.stdout);
      const thirdConfig=JSON.parse(await readFile(configFile,"utf8"));
      const thirdBuildId=thirdConfig.build_id;
      assert.notEqual(thirdBuildId,newBuildId,"C must differ from B");
      assert.ok(thirdConfig.precache_critical.includes(thirdScriptUrl));
      assert.ok(thirdConfig.precache_critical.includes(thirdCssUrl));
      assert.ok(!thirdConfig.precache.includes(scriptUrl),
        "B's removed JS must not be in the new release manifest");
      await page.evaluate(async () => {
        const reg=await navigator.serviceWorker.getRegistration();
        if(!reg)throw Error("No B registration before C");
        await reg.update();
      });
      await page.waitForFunction(id=>
        document.querySelector('meta[name="efhc-build-id"]')?.content===id &&
        window.__EFHC_THIRD_PWA_ASSET__===true,
      thirdBuildId,{timeout:65000});
      const cLive=await page.evaluate(()=>({
        build:document.querySelector('meta[name="efhc-build-id"]')?.content,
        third:Boolean(window.__EFHC_THIRD_PWA_ASSET__),
        css:getComputedStyle(document.documentElement)
          .getPropertyValue("--efhc-upgrade-css-proof").trim(),
        react:Boolean(document.querySelector("#__next")),
      }));
      assert.deepEqual(cLive,{build:thirdBuildId,third:true,css:"third",react:true},
        "A→B→C did not activate a coherent third HTML/JS/CSS release");
      const thirdTab=await context.newPage();
      try {
        await context.setOffline(true);
        await thirdTab.goto(base,{waitUntil:"domcontentloaded",timeout:25000});
        const cOffline=await thirdTab.evaluate(() => ({
          build:document.querySelector('meta[name="efhc-build-id"]')?.content,
          third:Boolean(window.__EFHC_THIRD_PWA_ASSET__),
          css:getComputedStyle(document.documentElement)
            .getPropertyValue("--efhc-upgrade-css-proof").trim(),
          react:Boolean(document.querySelector("#__next")),
        }));
        assert.deepEqual(cOffline,{build:thirdBuildId,third:true,css:"third",react:true},
          "Offline A→B→C reopened mixed builds");
        // Native Serwist handles its own precache generations; the compatibility
        // contract for pre-Serwist open tabs is tested separately below.
        console.log("PWA_SERWIST_A_B_C_OFFLINE",JSON.stringify(cOffline));
      } finally {
        await context.setOffline(false);
        await thirdTab.close();
      }

      // A genuine pre-Serwist cache may exist in an old installed browser.
      // Do not serve a removed JS file from that cache after HTTP 404:
      // only the predecessor may use its own resources before handoff.
      // Serwist retires proven EFHC legacy buckets ONCE on native activation.
      const oldLegacy="efhc-pwa-test-prior-static";
      const oldRuntime="efhc-public-pages-test-prior";
      const oldStatic="efhc-static-assets-test-prior";
      const oldMedia="efhc-public-media";
      const oldLocale="efhc-public-translations";
      const unrelated="efhc-unrelated-app-test";
      const oldUrl=new URL("/efhc/_next/static/efhc-old-retired.js",origin).href;
      const stale=await context.newPage();
      const workerBeforeMigration=await readFile(workerFile,"utf8");
      const workerTimes=await stat(workerFile);
      try {
        await boundedSerwistPhase("legacy.stale.goto",()=>
          stale.goto(base+"offline.html",{waitUntil:"domcontentloaded",timeout:15000}),19000);
        await boundedSerwistPhase("legacy.seed",()=>page.evaluate(async ({oldLegacy,oldRuntime,oldStatic,oldMedia,oldLocale,unrelated,oldUrl})=>{
          const store=async (name,url,value)=>{
            const cache=await caches.open(name);
            await cache.put(url,new Response(value,{status:200}));
          };
          await store(oldLegacy,oldUrl,"legacy-old");
          await store(oldRuntime,new URL("/efhc/old-page/index.html",location.origin).href,"old-page");
          await store(oldStatic,new URL("/efhc/old-file.css",location.origin).href,"old-css");
          await store(oldMedia,new URL("/efhc/assets/efhc/legacy-cover.webp",location.origin).href,"old-media");
          await store(oldLocale,new URL("/efhc/locale/en.json",location.origin).href,"old-locale");
          await store(unrelated,new URL("/other-app/data.txt",location.origin).href,"other-app");
        },{oldLegacy,oldRuntime,oldStatic,oldMedia,oldLocale,unrelated,oldUrl}),15000);
        const onlineLegacy=await boundedSerwistPhase("legacy.fetch.no-fallback",()=>
          stale.evaluate(async url=>{
            const response=await fetch(url);
            return {status:response.status,content:await response.text()};
          },oldUrl),15000);
        assert.notEqual(onlineLegacy.content,"legacy-old",
          "A new Serwist worker must not serve obsolete JS from retired EFHC cache");
        const seeded=await page.evaluate(async names=>{
          const list=await caches.keys();
          return names.every(name=>list.includes(name));
        },[oldLegacy,oldRuntime,oldStatic,oldMedia,oldLocale]);
        assert.equal(seeded,true,"Legacy evidence must exist before native activation");
        // Change only the worker bytes: the same complete Serwist build stays
        // valid and a real waiting successor observes the old scoped tab.
        await writeFile(workerFile,
          workerBeforeMigration+"\n// native legacy retirement fixture\n","utf8");
        await utimes(workerFile,new Date(),new Date(Date.now()+5000));
        await page.evaluate(async()=>{
          const reg=await navigator.serviceWorker.getRegistration();
          if(!reg)throw Error("Missing active Serwist before legacy retirement");
          await reg.update();
        });
        await page.waitForFunction(async()=>{
          const reg=await navigator.serviceWorker.getRegistration();
          return Boolean(reg?.waiting?.state==="installed");
        },null,{timeout:18000});
        await page.waitForTimeout(1200);
        const stillWaiting=await page.evaluate(async()=>
          (await navigator.serviceWorker.getRegistration())?.waiting?.state);
        assert.equal(stillWaiting,"installed",
          "Unresponsive old tab must block a premature generation handoff");
        await stale.goto("about:blank",{waitUntil:"domcontentloaded",timeout:12000});
        await stale.waitForURL("about:blank",{waitUntil:"domcontentloaded",timeout:12000});
        await page.waitForFunction(async()=>{
          const reg=await navigator.serviceWorker.getRegistration();
          return Boolean(reg?.active?.state==="activated" && !reg.waiting);
        },null,{timeout:30000});
        await page.waitForFunction(async names=>{
          const list=await caches.keys();
          return names.every(name=>!list.includes(name));
        },[oldLegacy,oldRuntime,oldStatic,oldMedia,oldLocale],{timeout:18000});
        const kept=await page.evaluate(async name=>({
          names:await caches.keys(),
          unrelated:Boolean(await (await caches.open(name))
            .match(new URL("/other-app/data.txt",location.origin).href)),
        }),unrelated);
        assert.ok(kept.names.includes(unrelated) && kept.unrelated,
          "Native legacy migration must not delete unrelated caches");
        console.log("PWA_SERWIST_LEGACY_SAFE_RETIREMENT",JSON.stringify({
          removed:5,unsafeTabBlocked:true,otherScopePreserved:true,
        }));
        await page.evaluate(name=>caches.delete(name),unrelated);
      }finally {
        await writeFile(workerFile,workerBeforeMigration,"utf8");
        await utimes(workerFile,workerTimes.atime,workerTimes.mtime);
        await stale.close().catch(()=>undefined);
      }
    }finally{
      await writeFile(workerFile,originalWorker,"utf8");
      await writeFile(configFile,originalConfig,"utf8");
      for(const [file,html] of originals)await writeFile(file,html,"utf8");
      await Promise.all([
        unlink(path.join(root,newScript)).catch(()=>undefined),
        unlink(path.join(root,newCss)).catch(()=>undefined),
        unlink(path.join(root,thirdScript)).catch(()=>undefined),
        unlink(path.join(root,thirdCss)).catch(()=>undefined),
      ]);
    }
  });
  await check("Serwist refuses unsafe native activation while older scoped clients exist", async () => {
    const workerPath=path.join(root,"sw.js");
    const originalWorker=await readFile(workerPath,"utf8");
    const originalTimes=await stat(workerPath);
    const isolated=await browser.newContext({serviceWorkers:"allow"});
    try {
      const first=await isolated.newPage();
      await first.goto(base+"offline.html",{waitUntil:"domcontentloaded",timeout:18000});
      await first.evaluate(async scope=>{
        await navigator.serviceWorker.register(scope+"sw.js",{scope,updateViaCache:"none"});
        await navigator.serviceWorker.ready;
      },base);
      await first.reload({waitUntil:"domcontentloaded",timeout:18000});
      await first.waitForFunction(()=>Boolean(navigator.serviceWorker.controller),null,{timeout:12000});
      const second=await isolated.newPage();
      await second.goto(base+"offline.html",{waitUntil:"domcontentloaded",timeout:18000});
      await second.waitForFunction(()=>Boolean(navigator.serviceWorker.controller),null,{timeout:12000});
      // A byte-level SW update with the same valid Serwist manifest isolates
      // the native message protocol; no fake service worker replaces Serwist.
      await writeFile(workerPath,originalWorker+"\n// guarded message protocol browser proof\n");
      await utimes(workerPath,new Date(),new Date(Date.now()+5000));
      await first.evaluate(async scope=>{
        const reg=await navigator.serviceWorker.getRegistration(scope);
        if(!reg)throw Error("Expected first Serwist registration");
        await reg.update();
      },base);
      // Unsupported offline/legacy pages cannot approve automatic activation.
      const blocked = await boundedSerwistPhase("message.guard.waiting",()=>
        first.evaluate(async scope=>{
          const deadline=Date.now()+18000;
          while(Date.now()<deadline){
            const reg=await navigator.serviceWorker.getRegistration(scope);
            if(reg?.waiting?.state==="installed" && !reg.installing){
              const channel=new MessageChannel();
              const answer=new Promise((resolve,reject)=>{
                const timer=setTimeout(()=>reject(Error("Safety vote timeout")),7000);
                channel.port1.onmessage=event=>{
                  clearTimeout(timer);channel.port1.close();resolve(event.data);
                };
              });
              reg.waiting.postMessage({type:"EFHC_PWA_CHECK_CLIENTS"},[channel.port2]);
              return {waiting:reg.waiting.state,answer:await answer};
            }
            await new Promise(resolve=>setTimeout(resolve,75));
          }
          throw Error("No waiting Serwist worker found");
        },base),26000);
      assert.equal(blocked.waiting,"installed");
      assert.equal(blocked.answer.safe,false,
        "An unsupported legacy tab must block forced activation");
      await first.waitForTimeout(500);
      assert.equal(await first.evaluate(async scope=>
        (await navigator.serviceWorker.getRegistration(scope))?.waiting?.state,
        base),"installed","Unsafe old client was replaced unexpectedly");
      await Promise.all([
        first.goto("about:blank",{waitUntil:"domcontentloaded",timeout:12000}),
        second.goto("about:blank",{waitUntil:"domcontentloaded",timeout:12000}),
      ]);
      const successor=await isolated.newPage();
      await successor.goto(base+"offline.html",{waitUntil:"domcontentloaded",timeout:18000});
      await successor.waitForFunction(async scope=>{
        const reg=await navigator.serviceWorker.getRegistration(scope);
        return Boolean(reg?.active?.state==="activated" && !reg.waiting);
      },base,{timeout:18000});
      console.log("PWA_SERWIST_SAFE_MESSAGE_GATE_PASS",JSON.stringify(blocked));
    } finally {
      await writeFile(workerPath,originalWorker,"utf8");
      // Do not poison the next interrupted-update test: preserve this
      // fixture's original HTTP Last-Modified rather than a future timestamp.
      await utimes(workerPath,originalTimes.atime,originalTimes.mtime);
      await boundedSerwistPhase("message.guard.context.close",()=>isolated.close(),15000);
    }
  });
  await check("Serwist failed critical update retains the previously installed offline worker",async()=>{
    const missingUrl=exportConfig.precache_critical.find(url=>
      url.endsWith("/offline-readonly.html"));
    assert.ok(missingUrl,"Critical offline fallback must be in the Serwist install manifest");
    const missingPath=path.join(root,missingUrl.slice("/efhc/".length));
    const workerPath=path.join(root,"sw.js");
    const originalCritical=await readFile(missingPath);
    const originalWorker=await readFile(workerPath,"utf8");
    const isolated=await browser.newContext({serviceWorkers:"allow"});
    try {
      const tab=await isolated.newPage();
      await boundedSerwistPhase("interrupt.install.baseline",()=>
        tab.goto(base+"offline.html",{waitUntil:"domcontentloaded",timeout:15000}),19000);
      const installed=await boundedSerwistPhase("interrupt.worker.install",()=>tab.evaluate(async appBase=>{
        const reg=await navigator.serviceWorker.register(appBase+"sw.js",{
          scope:appBase,updateViaCache:"none",
        });
        const active=await Promise.race([
          navigator.serviceWorker.ready.then(r=>r.active),
          new Promise((_,reject)=>setTimeout(()=>
            reject(Error("Original Serwist install timeout")),30000)),
        ]);
        return Boolean(active&&reg.active);
      },base),35000);
      assert.equal(installed,true,"Predecessor must be active before interrupted update");
      // Revision-aware precaching may reuse an unchanged critical entry even
      // if its original file disappears. Change the actual compiled critical
      // manifest URL so the successor MUST fetch a missing dependency; only
      // modifying the worker's trailing comment does not prove install failure.
      const unavailableUrl=missingUrl.replace(
        /offline-readonly\.html$/,"offline-unavailable-critical.html");
      assert.notEqual(unavailableUrl,missingUrl);
      assert.ok(originalWorker.includes(missingUrl),
        "The real Serwist worker must contain the critical manifest URL");
      const incompleteWorker=originalWorker.replaceAll(missingUrl,unavailableUrl)+
        "\n/* synthetic incomplete successor, not a release */\n";
      // Python's local static server exposes Last-Modified with one-second
      // precision. An immediate rewrite can appear unchanged to the browser
      // update fetch (HTTP 304), never triggering the negative install.
      // Give the deliberately broken, TEST-ONLY successor a distinct mtime.
      const originalHttp=await tab.request.get(base+"sw.js",{
        headers:{"Cache-Control":"no-cache"},
      });
      const previousModified=originalHttp.headers()["last-modified"];
      await writeFile(workerPath,incompleteWorker,"utf8");
      await utimes(workerPath,new Date(),new Date(Date.now()+5000));
      await unlink(missingPath);
      const served=await tab.request.get(base+"sw.js",{
        headers:{"Cache-Control":"no-cache"},
      });
      assert.equal(served.ok(),true,"Updated worker must be served from local export");
      assert.ok((await served.text()).includes(unavailableUrl),
        "The browser must be offered the intentionally broken critical manifest");
      const currentModified=served.headers()["last-modified"];
      assert.ok(currentModified && previousModified &&
        currentModified!==previousModified,
        "A new worker must have a distinct HTTP Last-Modified for the real update test");
      console.log("PWA_SERWIST_INTERRUPT_SCRIPT_HTTP",JSON.stringify({
        previousModified,currentModified,
      }));
      const observed={workers:[],criticalRequests:[],criticalResponses:[]};
      isolated.on("serviceworker",worker=>observed.workers.push(worker.url()));
      isolated.on("request",request=>{
        if(request.url().includes("offline-unavailable-critical.html")) {
          observed.criticalRequests.push(request.url());
        }
      });
      isolated.on("response",response=>{
        if(response.url().includes("offline-unavailable-critical.html")) {
          observed.criticalResponses.push({url:response.url(),status:response.status()});
        }
      });
      const verdict=await boundedSerwistPhase("interrupt.worker.update",()=>tab.evaluate(async appBase=>{
        const reg=await navigator.serviceWorker.getRegistration(appBase);
        if(!reg?.active) throw Error("Predecessor not registered");
        const predecessor=reg.active;
        const events=[];
        return await new Promise(resolve=>{
          let finished=false;
          const complete=result=>{
            if(finished)return;
            finished=true;
            clearTimeout(timeout);
            reg.removeEventListener("updatefound",onNew);
            resolve({result,events,oldStillActive:reg.active===predecessor,
              activeState:reg.active?.state||null,
              installingState:reg.installing?.state||null,
              waitingState:reg.waiting?.state||null,
              controllerState:navigator.serviceWorker.controller?.state||null});
          };
          const onNew=()=>{
            const next=reg.installing;
            events.push("observed-installing:"+(next?.state||"none"));
            if(!next)return;
            const onState=()=>{
              events.push("installing-state:"+next.state);
              if(next.state==="redundant")complete("rejected");
              else if(next.state==="activated")complete("unexpected_activation");
            };
            next.addEventListener("statechange",onState);
            onState();
          };
          const timeout=setTimeout(()=>complete("timeout"),20000);
          reg.addEventListener("updatefound",onNew);
          events.push("update-called");
          void reg.update().then(
            ()=>{events.push("update-resolved");onNew();},
            error=>{events.push("update-rejected:"+String(error));complete("rejected");}
          );
          onNew();
        });
      },base),28000);
      console.log("PWA_SERWIST_INTERRUPT_DIAGNOSTIC",JSON.stringify({verdict,observed}));
      assert.equal(verdict.result,"rejected",
        "Serwist must reject a new worker whose critical file is missing");
      assert.equal(verdict.oldStillActive,true,
        "Failed successor must not replace the previously active worker");
      assert.equal(verdict.activeState,"activated");
      assert.equal(verdict.waitingState,null);
      await isolated.setOffline(true);
      const offline=await verifyOfflineSplashReload(tab,"interrupt.predecessor.offline");
      console.log("PWA_SERWIST_INTERRUPTED_INSTALL_SAFE",
        JSON.stringify({verdict,offline}));
    }finally{
      await Promise.all([
        writeFile(workerPath,originalWorker,"utf8"),
        writeFile(missingPath,originalCritical),
      ]);
      await boundedSerwistPhase("interrupt.context.close",()=>isolated.close(),11000);
    }
  });
  await check("Serwist keeps the installed offline shell when Chromium media cache quota is exhausted",async()=>{
    // Dedicated browser profile and real CDP quota: no synthetic quota-success
    // flag, no changes to the main page or user-scoped browser storage.
    const quotaFile=path.join(root,"quota-overflow.webp");
    const isolated=await browser.newContext({serviceWorkers:"allow"});
    let protocol;
    try {
      await writeFile(quotaFile,Buffer.alloc(5*1024*1024,0x52));
      const tab=await isolated.newPage();
      await boundedSerwistPhase("quota.baseline.goto",()=>
        tab.goto(base+"offline.html",{waitUntil:"domcontentloaded",timeout:18000}),22000);
      await boundedSerwistPhase("quota.worker.ready",()=>tab.evaluate(async appBase=>{
        await navigator.serviceWorker.register(appBase+"sw.js",{
          scope:appBase,updateViaCache:"none",
        });
        return await Promise.race([
          navigator.serviceWorker.ready.then(reg=>Boolean(reg.active)),
          new Promise((_,reject)=>setTimeout(()=>
            reject(Error("Quota baseline Serwist install timeout")),30000)),
        ]);
      },base),35000);
      await tab.waitForFunction(()=>Boolean(navigator.serviceWorker.controller),
        null,{timeout:12000});
      protocol=await isolated.newCDPSession(tab);
      const before=await protocol.send("Storage.getUsageAndQuota",{origin});
      assert.ok(Number.isFinite(before.usage)&&before.usage>=0,
        "Actual Chromium storage usage is required for the quota test");
      const limit=Math.ceil(before.usage+256*1024);
      await protocol.send("Storage.overrideQuotaForOrigin",{origin,quotaSize:limit});
      const constrained=await protocol.send("Storage.getUsageAndQuota",{origin});
      assert.equal(constrained.overrideActive,true,
        "Chromium must confirm that a real quota override is active");
      assert.ok(constrained.quota < 5*1024*1024+before.usage,
        "The new media payload must exceed the constrained storage budget");
      const media=await boundedSerwistPhase("quota.media.fetch",()=>tab.evaluate(
        async url=>{
          try {
            const response=await fetch(url,{cache:"no-store"});
            const body=await response.arrayBuffer();
            return {ok:response.ok,status:response.status,bytes:body.byteLength};
          } catch(error) {
            return {ok:false,status:null,error:String(error)};
          }
        },base+"quota-overflow.webp"),20000);
      assert.equal(media.bytes,5*1024*1024,
        "The entire quota-overflow media response must be consumed before disabling network");
      const state=await tab.evaluate(async url=>{
        const names=await caches.keys();
        const cached=[];
        for(const name of names) {
          if(await (await caches.open(name)).match(url))cached.push(name);
        }
        return {names,mediaCachedIn:cached};
      },base+"quota-overflow.webp");
      const precache=await tab.evaluate(async()=>{
        const names=await caches.keys();
        const details=[];
        for(const name of names) {
          const cached=await caches.open(name);
          const urls=(await cached.keys()).map(request=>new URL(request.url).pathname);
          details.push({name,count:urls.length,
            offlineHtml:urls.includes("/efhc/offline.html"),
            offlineReadonly:urls.includes("/efhc/offline-readonly.html")});
        }
        const registration=await navigator.serviceWorker.getRegistration();
        return {controller:Boolean(navigator.serviceWorker.controller),
          activeState:registration?.active?.state||null,details};
      });
      console.log("PWA_SERWIST_QUOTA_BEFORE_OFFLINE",JSON.stringify({
        before:{usage:before.usage,quota:before.quota},
        constrained:{usage:constrained.usage,quota:constrained.quota,
          overrideActive:constrained.overrideActive},
        media,state,precache,
      }));
      await isolated.setOffline(true);
      const offline=await verifyOfflineSplashReload(tab,"quota.predecessor.offline");
      console.log("PWA_SERWIST_QUOTA_DIAGNOSTIC",JSON.stringify({
        before:{usage:before.usage,quota:before.quota},
        constrained:{usage:constrained.usage,quota:constrained.quota,
          overrideActive:constrained.overrideActive},
        media,state,precache,offline,
      }));
      assert.equal(media.ok,true,
        "Runtime public media must remain accessible online when caching exceeds quota");
      assert.equal(state.mediaCachedIn.length,0,
        "Oversized media must not be retained beyond the measured quota");
    } finally {
      if(protocol) {
        await protocol.send("Storage.overrideQuotaForOrigin",{origin})
          .catch(()=>undefined);
        await protocol.detach().catch(()=>undefined);
      }
      await isolated.setOffline(false).catch(()=>undefined);
      await isolated.close().catch(()=>undefined);
      await unlink(quotaFile).catch(()=>undefined);
    }
  });
  if(targetedChecks.length)assert.deepEqual(results.map(row=>row.name).sort(),[...targetedChecks].sort(),"All explicitly approved rendered checks ran and passed");
  assert.equal(isolatedFailures.length,0,"PWA independent failures: "+JSON.stringify(isolatedFailures));
  assert.deepEqual(errors,[],"unhandled page errors");
} finally {
  await context.setOffline(false).catch(()=>undefined);
  await writeFile(path.join(artifactDir,"pwa-cache-integration.json"),JSON.stringify({
    base,results,errors,build:"ephemeral",physicalPagesDeploy:false,telegramWebView:"NOT_RUN",vps:"NOT_RUN",
  },null,2));
  await context.unrouteAll({behavior:"ignoreErrors"}).catch(()=>undefined);
  await browser.close();
}
