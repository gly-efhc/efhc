import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {stripTypeScriptTypes} from "node:module";
import {runInNewContext} from "node:vm";
const read=p=>readFileSync(new URL("../../../"+p,import.meta.url),"utf8");
const js=p=>stripTypeScriptTypes(read(p).replace(/^import[\s\S]*?;\s*$/gm,"").replace(/^export /gm,""));
function fakeSdk(){
  let now=0,seq=0, timers=new Map(), calls=[], controllerResolve, controllerReject, destroyed=0;
  const flush=async()=>{for(let i=0;i<40;i++)await Promise.resolve()};
  const window={setTimeout(fn,ms){const id=++seq;timers.set(id,{at:now+ms,fn});return id},clearTimeout(id){timers.delete(id)},Adsgram:{init(){return {show(){return new Promise((resolve,reject)=>{controllerResolve=resolve;controllerReject=reject})},destroy(){destroyed++}}}}};
  const advance=async ms=>{const target=now+ms;while(true){const next=[...timers].filter(([,v])=>v.at<=target).sort((a,b)=>a[1].at-b[1].at)[0];if(!next)break;now=next[1].at;timers.delete(next[0]);next[1].fn();await flush()}now=target;await flush()};
  const base={session_id:"s1",provider:{code:"adsgram",public_config:{block_id:"68274",efhc_timeout_sec:8}},reward_efhcb:"0.01000000",rewarded:false,status:"provider_selected",verification_level:"C"};
  class ApiError extends Error{}
  const apiRequest=async (path,method,opts)=>{calls.push({path,body:opts?.body});if(path==="/ads/session")return base;if(path.endsWith("/fallback"))return {...base,status:"no_fill"};if(path.endsWith("/client-complete"))return {...base,rewarded:true,status:"rewarded"};return base};
  const context={window,ApiError,apiRequest,cmp8:()=>0,loadProviderScript:async()=>{},console,Date};
  const manager=runInNewContext(js("frontend/src/lib/ads/providers/adsgram.ts")+"\nconst getClientAdProvider=()=>adsgramClientAdapter;\n"+js("frontend/src/lib/ads/AdManager.ts")+"\nAdManager",context);
  return {manager,calls,advance,flush,get destroyed(){return destroyed},complete:()=>controllerResolve({done:true,error:false,state:"destroy"}),skip:()=>controllerReject({done:false,error:false,state:"destroy"})};
}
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
});
