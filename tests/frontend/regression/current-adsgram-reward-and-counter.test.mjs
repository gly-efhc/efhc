import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import {runInNewContext} from "node:vm";
import {createRequire} from "node:module";
const read=p=>readFileSync(new URL("../../../"+p,import.meta.url),"utf8");
const js=p=>compileTestSnippet(read(p).replace(/^import[\s\S]*?;\s*$/gm,"").replace(/^export /gm,""));
function fakeSdk({loader=async()=>{},deferCompletion=false}={}){
  let now=0,seq=0, timers=new Map(), calls=[], controllerResolve, controllerReject, finishCompletion, destroyed=0, holds=0; const listeners=new Map(), docListeners=new Map();
  const flush=async()=>{for(let i=0;i<40;i++)await Promise.resolve()};
  const window={setTimeout(fn,ms){const id=++seq;timers.set(id,{at:now+ms,fn});return id},clearTimeout(id){timers.delete(id)},Adsgram:{init(){return {show(){return new Promise((resolve,reject)=>{controllerResolve=resolve;controllerReject=reject})},destroy(){destroyed++},addEventListener(name,cb){listeners.set(name,cb)},removeEventListener(name,cb){if(listeners.get(name)===cb)listeners.delete(name)}}}}};
  const advance=async ms=>{const target=now+ms;while(true){const next=[...timers].filter(([,v])=>v.at<=target).sort((a,b)=>a[1].at-b[1].at)[0];if(!next)break;now=next[1].at;timers.delete(next[0]);next[1].fn();await flush()}now=target;await flush()};
  const base={session_id:"s1",provider:{code:"adsgram",public_config:{block_id:"68274",efhc_timeout_sec:8}},reward_efhcb:"0.01000000",rewarded:false,status:"provider_selected",verification_level:"C"};
  class ApiError extends Error{}
  const apiRequest=async (path,method,opts)=>{calls.push({path,body:opts?.body});if(path==="/ads/session")return base;if(path.endsWith("/fallback"))return {...base,status:"no_fill"};if(path.endsWith("/client-complete"))return deferCompletion?await new Promise(resolve=>{finishCompletion=()=>resolve({...base,rewarded:true,status:"rewarded"})}):{...base,rewarded:true,status:"rewarded"};return base};
  const document={addEventListener(name,cb){docListeners.set(name,cb)},removeEventListener(name,cb){if(docListeners.get(name)===cb)docListeners.delete(name)}};
  const holdPwaActivationDuringAd=()=>{holds++;return ()=>{holds--}};
  const context={window,document,ApiError,apiRequest,cmp8:()=>0,loadProviderScript:loader,console,Date,Error,holdPwaActivationDuringAd};
  const manager=runInNewContext(js("frontend/src/lib/ads/providers/adsgram.ts")+"\nconst getClientAdProvider=()=>adsgramClientAdapter;\n"+js("frontend/src/lib/ads/AdManager.ts")+"\nAdManager",context);
  return {manager,calls,advance,flush,finishCompletion:()=>finishCompletion?.(),get destroyed(){return destroyed},get holds(){return holds},mediaViolation:()=>docListeners.get("securitypolicyviolation")?.({effectiveDirective:"media-src",disposition:"enforce"}),fail:()=>controllerReject({done:false,error:true,state:"playing",description:"not retained"}),complete:()=>controllerResolve({done:true,error:false,state:"destroy"}),skip:()=>controllerReject({done:false,error:false,state:"destroy"}),event:name=>listeners.get(name)?.(),get listeners(){return listeners.size}};
}

test("server CSP permits the official AdsGram SDK without granting arbitrary script origins", async () => {
  // Evaluate the actual Next server configuration in an isolated environment.
  // GitHub Pages' static export intentionally does not emit these headers.
  const module = { exports: {} };
  runInNewContext(read("frontend/next.config.js"), {
    module, require: createRequire(import.meta.url),
    process: { env: {} }, __dirname: "/efhc/frontend",
  });
  const routes = await module.exports.headers();
  const policy = routes.find(row => row.source === "/:path*").headers
    .find(header => header.key === "Content-Security-Policy").value;
  const directives = Object.fromEntries(policy.split(";").map(value => {
    const [name, ...tokens] = value.trim().split(/\s+/);
    return [name, tokens];
  }));
  const sdk = read("frontend/src/lib/ads/providers/adsgram.ts")
    .match(/const ADSGRAM_SDK = "([^"]+)"/)?.[1];
  assert.equal(sdk, "https://sad.adsgram.ai/js/sad.min.js");
  assert.deepEqual(directives["script-src"], [
    "'self'", "'unsafe-inline'", "'unsafe-eval'",
    "https://telegram.org", new URL(sdk).origin,
  ]);
  assert.equal(directives["script-src"].includes("https://unrelated.example"), false);
  assert.equal("script-src-elem" in directives, false);
  assert.deepEqual(directives["default-src"], ["'self'"]);
  assert.deepEqual(directives["connect-src"], ["'self'", "https:", "wss:"]);
  assert.deepEqual(directives["frame-src"], ["'self'", "https:"]);
  // Real RELEASE reports an enforced media-src violation before the first ad frame.
  // Explicit media permissions must not broaden any other directive.
  assert.deepEqual(directives["media-src"], ["'self'", "https:", "blob:"]);
  assert.equal(policy, [
    "default-src 'self'",
    "base-uri 'self'",
    "object-src 'none'",
    "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org",
    "form-action 'self'",
    "img-src 'self' data: blob: https:",
    "media-src 'self' https: blob:",
    "font-src 'self' data:",
    "style-src 'self' 'unsafe-inline'",
    "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://telegram.org https://sad.adsgram.ai",
    "connect-src 'self' https: wss:",
    "frame-src 'self' https:",
    "upgrade-insecure-requests",
  ].join("; "));
});

test("AdsGram completes a long rewarded playback once; timeout or skip never credits or falls back",async()=>{
  const h=fakeSdk(), p=h.manager.runRewardedAd({taskCode:"task",appLanguage:"ru"});p.catch(()=>{});
  await h.flush();await h.advance(170000);
  assert.equal(h.calls.filter(x=>x.path.endsWith("/fallback")).length,0);
  h.complete();const result=await p;assert.equal(result.session.rewarded,true);
  assert.equal(h.calls.filter(x=>x.path.endsWith("/client-complete")).length,1);
  const l=fakeSdk(), timeout=l.manager.runRewardedAd({taskCode:"task",appLanguage:"ru"});timeout.catch(()=>{});
  await l.flush();await l.advance(180000);
  await assert.rejects(timeout,/PLAYBACK_TIMEOUT/);assert.equal(l.destroyed,1);l.complete();await l.flush();
  assert.equal(l.calls.filter(x=>/\/(fallback|client-complete)$/.test(x.path)).length,0);
  const sk=fakeSdk(), skipped=sk.manager.runRewardedAd({taskCode:"task",appLanguage:"ru"});skipped.catch(()=>{});
  await sk.flush();sk.skip();await assert.rejects(skipped,/USER_SKIPPED/);
  assert.equal(sk.calls.filter(x=>/\/(fallback|client-complete)$/.test(x.path)).length,0);
  for(const [event,code] of [["onTooLongSession","PROVIDER_SESSION_EXPIRED"],["onNonStopShow","PROVIDER_COOLDOWN"],["onBannerNotFound","NO_FILL"]]){
    const e=fakeSdk(), attempt=e.manager.runRewardedAd({taskCode:"task",appLanguage:"ru"});attempt.catch(()=>{});
    await e.flush();e.event(event);await assert.rejects(attempt,new RegExp(code));await e.flush();
    assert.equal(e.calls.filter(x=>/\/(fallback|client-complete)$/.test(x.path)).length,0);
    assert.ok(e.calls.some(x=>x.path.endsWith("/event")&&x.body.event_type==="client_failure"&&x.body.metadata.reason===code));
    assert.equal(e.listeners,0);
  }
  const page=read("frontend/src/pages/tasks.tsx");
  const flow=page.slice(page.indexOf("const watchAd"),page.indexOf("const closeAdResult"));
  assert.doesNotMatch(flow.slice(0,flow.indexOf("catch (error")),/setAdOpen\(true\)/);
  assert.match(flow,/catch \(error[\s\S]*?setAdOpen\(true\)/);
  assert.match(page,/PROVIDER_SESSION_EXPIRED/);
});
test("Remaining ad views reflect only current UTC server reward counts and actual task limit",()=>{
  const path="frontend/src/lib/ads/dailyProgress.ts";
  const page=read("frontend/src/pages/tasks.tsx");
  assert.match(page,/adDailyProgress\(state\?\.progress,/);
  const {adDailyProgress}=runInNewContext(js(path)+"\n({adDailyProgress});");
  const today="2026-12-27";const p=(limit,rewarded,utc_date=today)=>({ad_daily_limit:limit,ad_daily_rewarded:rewarded,ad_utc_date:utc_date});
  assert.equal(adDailyProgress(p(10,0),today).label,"10/10");
  assert.equal(adDailyProgress(p(10,1),today).label,"09/10");
  assert.equal(adDailyProgress(p(20,1),today).label,"19/20");
  assert.equal(adDailyProgress(p(20,20),today).label,"00/20");
  assert.equal(adDailyProgress(p(10,11),today).remaining,0);
  assert.equal(adDailyProgress(p(20,1,"2026-12-26"),today),null);
  assert.equal(adDailyProgress(null,today),null);
  const css=read("frontend/src/styles/globals.css");
  assert.match(css,/data-ad-daily-counter="true"[^{}]*\.efhc-task-card_bottom\s*\{[^}]*grid-column:\s*3/);
  assert.match(css,/data-ad-daily-counter="true"[^{}]*\.efhc-task-card_daily-remaining\s*\{[^}]*grid-column:\s*2/);
});

test("AdsGram SDK load stage is diagnostic only; no shown or reward request",async()=>{
  const h=fakeSdk({loader:async()=>{const e=new Error("SDK_LOAD_FAILED");e.sdkStage="csp";throw e;}});
  const p=h.manager.runRewardedAd({taskCode:"task",appLanguage:"ru"});
  p.catch(()=>{});await h.flush();await assert.rejects(p,/SDK_LOAD_FAILED/);
  assert.equal(h.calls.filter(x=>/\/(shown|fallback|client-complete)$/.test(x.path)).length,0);
  assert.ok(h.calls.some(x=>x.path.endsWith("/event")&&x.body.event_type==="client_failure"&&
    x.body.metadata.reason==="SDK_LOAD_FAILED"&&x.body.metadata.sdk_stage==="csp"));
});

test("active ad hold spans actual SDK and server completion; diagnostic categories cannot complete an ad",async()=>{
  const h=fakeSdk({deferCompletion:true}), p=h.manager.runRewardedAd({taskCode:"task",appLanguage:"ru"});
  p.catch(()=>{});await h.flush();assert.equal(h.holds,1);
  h.event("onStart");h.mediaViolation();h.event("onError");h.event("onReward");await h.flush();
  assert.equal(h.holds,1);assert.equal(h.calls.filter(x=>x.path.endsWith("/client-complete")).length,0);
  h.complete();await h.flush();assert.equal(h.holds,1);h.finishCompletion();await p;assert.equal(h.holds,0);
  const diag=h.calls.find(x=>x.path.endsWith("/client-complete")).body.payload.sdk_lifecycle;
  assert.equal(diag.started,true);assert.equal(diag.sdk_error_event,true);assert.equal(diag.media_csp_blocked,true);
  assert.equal(diag.state,"destroy");assert.equal(diag.done,true);assert.equal(diag.error,false);
  assert.equal(diag.sdk_reward_event,true);assert.equal(diag.sdk_skip_event,false);
  assert.equal(diag.description,undefined);
  const f=fakeSdk(), rejected=f.manager.runRewardedAd({taskCode:"task",appLanguage:"ru"});
  rejected.catch(()=>{});await f.flush();f.event("onStart");f.event("onSkip");f.fail();
  await assert.rejects(rejected,/PLAYBACK_FAILED/);await f.flush();assert.equal(f.holds,0);
  const failure=f.calls.find(x=>x.body?.event_type==="client_failure").body.metadata.sdk_lifecycle;
  assert.equal(failure.state,"playing");assert.equal(failure.error,true);assert.equal(failure.description,undefined);
  assert.equal(failure.sdk_skip_event,true);assert.equal(failure.sdk_reward_event,false);
  assert.equal(f.calls.filter(x=>x.path.endsWith("/client-complete")).length,0);
});

test("PWA active-ad hold is independent of short maintenance timeout and reference-counted",()=>{
  const raw=js("frontend/src/lib/pwaUpdateRequest.ts");
  const {holdPwaActivationDuringAd,isPwaAdActive}=runInNewContext(raw+"\n({holdPwaActivationDuringAd,isPwaAdActive})");
  assert.equal(isPwaAdActive(),false);
  const a=holdPwaActivationDuringAd(),b=holdPwaActivationDuringAd();
  assert.equal(isPwaAdActive(),true);a();a();assert.equal(isPwaAdActive(),true);
  b();assert.equal(isPwaAdActive(),false);
  const component=read("frontend/src/components/PwaRuntimeStatus.tsx");
  assert.match(component,/safeForMaintenance = \(\) => !disposed && !isPwaAdActive\(\)/);
  assert.match(component,/safeForUpgrade = \(\) =>[\s\S]*?safeForMaintenance\(\)/);
});
