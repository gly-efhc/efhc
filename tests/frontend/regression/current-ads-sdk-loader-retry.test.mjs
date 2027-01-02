import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";
import {compileTestSnippet} from "../helpers/test-compiler.mjs";

const source=readFileSync(new URL("../../../frontend/src/lib/ads/loadScript.ts",import.meta.url),"utf8");
const js=compileTestSnippet(source.replace(/^export /gm,""));

function fixture({appendEvent}={}) {
  const scripts=[], inserted=[], timers=new Map(), docListeners=new Map();
  let ready=false, seq=0;
  const listenerEvent=(target,name,event={})=>target.get(name)?.(event);
  const document={
    baseURI:"https://example.test/",
    querySelectorAll:()=>scripts,
    createElement(){
      const listeners=new Map();
      return {dataset:{},setAttribute(){},listeners,
        addEventListener:(name,fn)=>listeners.set(name,fn),
        removeEventListener:(name,fn)=>{if(listeners.get(name)===fn)listeners.delete(name)},
        remove(){const i=scripts.indexOf(this);if(i>=0)scripts.splice(i,1)},
        emit(name){listenerEvent(listeners,name)}};
    },
    head:{appendChild(script){
      scripts.push(script);inserted.push(script);
      if(appendEvent)script.emit(appendEvent);
    }},
    addEventListener:(name,fn)=>docListeners.set(name,fn),
    removeEventListener:(name,fn)=>{if(docListeners.get(name)===fn)docListeners.delete(name)},
  };
  const window={setTimeout(fn,ms){const id=++seq;timers.set(id,{fn,ms});return id},clearTimeout(id){timers.delete(id)}};
  const load=runInNewContext(js+"\nloadProviderScript",{document,window,URL});
  const options={timeoutMs:8000,isReady:()=>ready};
  return {scripts,inserted,timers,docListeners,load:()=>load("https://sad.adsgram.ai/js/sad.min.js",{},options),
    ready(){ready=true},notReady(){ready=false},expire(){for(const [key,value] of [...timers]){timers.delete(key);value.fn()}},
    csp(blockedURI,effectiveDirective="script-src-elem"){listenerEvent(docListeners,"securitypolicyviolation",{blockedURI,effectiveDirective})}};
}
const reason=stage=>error=>error?.message==="SDK_LOAD_FAILED"&&error?.sdkStage===stage;

test("failed script is removed and concurrent retry makes one fresh request",async()=>{
  const h=fixture(), first=h.load(), shared=h.load();
  assert.equal(first,shared);assert.equal(h.inserted.length,1);
  const old=h.scripts[0];old.emit("error");
  await assert.rejects(first,reason("script_error"));
  assert.equal(h.scripts.length,0);assert.equal(h.timers.size,0);assert.equal(h.docListeners.size,0);
  const retry=h.load();assert.equal(h.load(),retry);assert.equal(h.inserted.length,2);
  old.emit("load");h.ready();h.scripts[0].emit("load");await retry;
  assert.equal(h.scripts.length,1);await h.load();assert.equal(h.inserted.length,2);
});

test("finite loader timeout, missing global and CSP failures do not poison retries",async()=>{
  const h=fixture(), timed=h.load();
  assert.equal([...h.timers.values()][0].ms,8000);
  h.expire();await assert.rejects(timed,reason("timeout"));assert.equal(h.scripts.length,0);
  const missing=h.load();h.scripts[0].emit("load");await assert.rejects(missing,reason("missing_global"));
  const blocked=h.load();h.csp("https://sad.adsgram.ai");h.scripts[0].emit("error");
  await assert.rejects(blocked,reason("csp"));
  const unrelated=h.load();h.csp("https://other.example");h.scripts[0].emit("error");
  await assert.rejects(unrelated,reason("script_error"));
  const retry=h.load();h.ready();h.scripts[0].emit("load");await retry;
  h.notReady();const lost=h.load();assert.equal(h.scripts.length,1);
  h.ready();h.scripts[0].emit("load");await lost;
  assert.equal(h.inserted.length,6);
});

test("listeners and shared promise are installed before synchronous append error",async()=>{
  const h=fixture({appendEvent:"error"});
  await assert.rejects(h.load(),reason("script_error"));
  assert.equal(h.scripts.length,0);
  await assert.rejects(h.load(),reason("script_error"));
  assert.equal(h.inserted.length,2);assert.equal(h.timers.size,0);
});
