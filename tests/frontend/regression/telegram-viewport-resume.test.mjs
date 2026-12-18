import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import vm from "node:vm";
const require = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("../../../frontend/package.json", import.meta.url));
const ts = require("typescript");
const source = readFileSync(new URL("../../../frontend/src/lib/telegram.ts", import.meta.url), "utf8");

function harness() {
  const listeners = new Map(), windowEvents = new Map(), visualEvents = new Map(), documentEvents = new Map(), styles = new Map(), pending = new Map();
  let id = 0;
  const tg = {platform:"android",initData:"test",isActive:true,isExpanded:true,viewportHeight:700,viewportStableHeight:700,
    MainButton:{isVisible:false},onEvent:(k,v)=>listeners.set(k,v),offEvent:(k)=>listeners.delete(k),isVersionAtLeast:()=>true};
  const root = {dataset:{},clientHeight:700,style:{setProperty:(k,v)=>styles.set(k,v)}};
  const document = {documentElement:root,visibilityState:"visible",addEventListener:(k,v)=>documentEvents.set(k,v),removeEventListener:k=>documentEvents.delete(k)};
  const window = {Telegram:{WebApp:tg},innerHeight:700,visualViewport:{addEventListener:(k,v)=>visualEvents.set(k,v),removeEventListener:k=>visualEvents.delete(k)},addEventListener:(k,v)=>windowEvents.set(k,v),removeEventListener:k=>windowEvents.delete(k),
    requestAnimationFrame:fn=>{pending.set(++id,fn);return id;},cancelAnimationFrame:k=>pending.delete(k),
    setTimeout:fn=>{pending.set(++id,fn);return id;},clearTimeout:k=>pending.delete(k)};
  const mod={exports:{}};
  const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
  vm.runInNewContext(compiled,{exports:mod.exports,require:()=>({}),window,document,console});
  const flush=()=>{for(const [k,fn] of [...pending]){pending.delete(k);fn();}};
  return {api:mod.exports,tg,window,document,styles,listeners,windowEvents,visualEvents,documentEvents,pending,flush};
}
test("resume restores actual expanded viewport without accepting minimized metrics",()=>{
  const h=harness(),height=()=>h.styles.get("--efhc-telegram-layout-height");
  const off=h.api.onTelegramViewportChanged(()=>{});
  h.flush();assert.equal(height(),"700px");
  h.tg.isActive=false;h.listeners.get("deactivated")();
  h.window.innerHeight=70;h.tg.viewportHeight=70;h.tg.viewportStableHeight=70;
  h.listeners.get("viewportChanged")({isStateStable:true});h.flush();
  assert.equal(height(),"700px","inactive compact height cannot replace the last good boundary");
  h.tg.isActive=true;h.window.innerHeight=700;h.listeners.get("activated")();
  assert.equal(height(),"700px");h.flush();assert.equal(height(),"700px","old SDK metrics must not truncate resumed screen");
  h.listeners.get("viewportChanged")({isStateStable:true});h.flush();
  assert.equal(height(),"700px","late stable event with stale minimized metrics cannot truncate expanded viewport");
  h.tg.viewportStableHeight=680;h.tg.viewportHeight=680;h.window.innerHeight=680;
  h.listeners.get("viewportChanged")({isStateStable:false});h.flush();assert.equal(height(),"700px");
  h.listeners.get("viewportChanged")({isStateStable:true});h.flush();assert.equal(height(),"680px");
  off();assert.equal(h.listeners.size,0);assert.equal(h.windowEvents.size,0);assert.equal(h.documentEvents.size,0);assert.equal(h.pending.size,0);
});
test("compact and native-button viewport boundaries are preserved",()=>{
  const {api}=harness();
  assert.equal(api.resolveTelegramShellHeight(300,300,700,false,false,false),300);
  assert.equal(api.resolveTelegramShellHeight(640,640,700,true,true,true),640);
  assert.equal(api.resolveTelegramShellHeight(70,700,700,true,false,false),700);
  assert.equal(api.resolveTelegramShellHeight(700,500,500,true,false,false),500);
  assert.equal(api.resolveTelegramShellHeight(0,0,700,true,true,false),700);
});
test("Panels only hides the native button and preserves the in-page activation",()=>{
  const page=readFileSync(new URL("../../../frontend/src/pages/panels.tsx",import.meta.url),"utf8");
  assert.doesNotMatch(page,/telegramMainButtonOnClick|show:\s*true/);
  assert.match(page,/telegramMainButtonSet\(\{ text: "", show: false \}\)/);
  assert.match(page,/onClick=\{activatePanel\}/);
});

test("resume accepts delayed Telegram activation and rejects full-screen safe-area padding",()=>{
  const h=harness(),height=()=>h.styles.get("--efhc-telegram-layout-height");
  const off=h.api.onTelegramViewportChanged(()=>{});
  h.flush();
  h.tg.safeAreaInset={top:24,bottom:16};h.tg.contentSafeAreaInset={top:28,bottom:20};
  h.api.applyTelegramCssVars();assert.equal(h.styles.get("--tg-safe-bottom"),"20px");
  h.tg.isActive=false;h.listeners.get("deactivated")();
  h.tg.contentSafeAreaInset={top:650,bottom:650};
  h.api.applyTelegramCssVars();assert.equal(h.styles.get("--tg-safe-bottom"),"20px");
  h.window.innerHeight=70;h.tg.viewportStableHeight=70;h.tg.viewportHeight=70;
  h.documentEvents.get("visibilitychange")();
  h.tg.isActive=true;
  h.listeners.get("viewportChanged")({isStateStable:false});h.flush();
  assert.equal(height(),"700px","resume must keep the previous expanded shell");
  h.window.innerHeight=700;h.tg.viewportHeight=700;h.tg.viewportStableHeight=700;
  h.listeners.get("viewportChanged")({isStateStable:true});h.flush();
  assert.equal(height(),"700px");
  assert.equal(h.styles.get("--tg-safe-bottom"),"16px","invalid content inset falls back to valid device inset");
  h.tg.safeAreaInset=undefined;h.tg.contentSafeAreaInset=undefined;
  h.api.applyTelegramCssVars();assert.equal(h.styles.get("--tg-safe-bottom"),"0px","absent inset clears stale padding");
  off();assert.equal(h.pending.size,0);
});

test("expanded Android shell recovers after the keyboard without a final Telegram event",()=>{
  for (const browserResizeFirst of [false, true]) {
    const h=harness(), height=()=>h.styles.get("--efhc-telegram-layout-height");
    const off=h.api.onTelegramViewportChanged(()=>{});
    h.flush();
    assert.equal(height(),"700px");
    h.window.innerHeight=450;h.tg.viewportHeight=450;h.tg.viewportStableHeight=450;
    h.listeners.get("viewportChanged")({isStateStable:true});h.flush();
    assert.equal(height(),"450px","the keyboard can reduce the usable height");
    h.window.innerHeight=700;
    if (browserResizeFirst) h.visualEvents.get("resize")();
    h.listeners.get("viewportChanged")({isStateStable:false});
    if (!browserResizeFirst) h.visualEvents.get("resize")();
    h.flush();
    assert.equal(height(),"700px","browser recovery must not wait for Telegram's final event");
    h.listeners.get("viewportChanged")({isStateStable:true});h.flush();
    assert.equal(height(),"700px","a late short SDK height must not undo browser recovery");
    off();
    assert.equal(h.visualEvents.size,0);
  }
});
