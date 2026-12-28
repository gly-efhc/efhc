import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import vm from "node:vm";

const require=createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("../../../frontend/package.json",import.meta.url));
const ts=require("typescript");
const {z}=require("zod");
const read=p=>readFileSync(new URL("../../../frontend/src/"+p,import.meta.url),"utf8");
const compile=p=>ts.transpileModule(read(p),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText;

test("USER export executes real grant validation and shared native or browser delivery", async()=>{
  let actor="Bearer fixture-A",revision=1,requests=0,anchorClicks=0,openLinks=0,nativeCalls=0;
  let nativeMode="accept",origin="https://api.example",changeOwner=false,malformed=false,telegram=true;
  let lastNative,lastBrowser,heldCallback;
  const ticket="A".repeat(43);
  const webApp={
    initData:"fixture",
    isVersionAtLeast:()=>true,
    downloadFile(args,cb){
      nativeCalls++;lastNative=args;
      if(nativeMode==="throw")throw new Error("native fixture failure");
      if(nativeMode==="hold"){heldCallback=cb;return;}
      cb(nativeMode==="accept");
    },
    openLink(url){openLinks++;lastBrowser=url;}
  };
  const globals={URL,URLSearchParams,process:{env:{NEXT_PUBLIC_EFHC_DATA_SOURCE:"demo_backend"}},
    window:{setTimeout,clearTimeout,location:{origin:"https://app.example"}},
    document:{createElement(){return {click(){anchorClicks++;lastBrowser=this.href;},remove(){}};},
      body:{appendChild(){}}}};
  const helper={...globals,exports:{},require(path){
    if(path==="./telegram")return {getTelegramWebApp:()=>telegram?webApp:null,isTelegramMiniApp:()=>telegram};
    if(path==="../demo/config")return {demoApiOrigin:()=>"https://api.example"};
    throw new Error("Unexpected module "+path);
  }};
  vm.runInNewContext(compile("lib/preparedFileDownload.ts"),helper);
  const service={...globals,exports:{},require(path){
    if(path==="zod")return {z};
    if(path==="../lib/api/db-id")return {dbIdSchema:z.string()};
    if(path==="../types/identity")return {parseGlobalId:x=>x};
    if(path==="../lib/api")return {apiRequest(){throw new Error("Unexpected unrelated API");}};
    if(path==="../lib/auth-session")return {getAuthAuthorizationHeader:()=>actor,getAuthSessionRevision:()=>revision};
    if(path==="../lib/preparedFileDownload")return helper.exports;
    if(path==="../data/transport")return {async transportRawRequest(path,method,options){
      assert.equal(method,"POST"); assert.equal(options.beforeSend(),true);
      const url=new URL(path,origin);
      assert.equal(url.pathname,"/profile/history/export-ticket");
      assert.equal(url.searchParams.has("global_id"),false);
      const category=url.searchParams.get("category"),format=url.searchParams.get("format");
      requests++;
      const result=new Response(JSON.stringify({ticket:malformed?"bad":ticket,
        filename:`EFHC_${category}_2026-12-28.${format}`}),{headers:{"content-type":"application/json"}});
      Object.defineProperty(result,"url",{value:origin+"/api"+path});
      if(changeOwner){actor="Bearer fixture-B";revision++;}
      return result;
    }};
    throw new Error("Unexpected module "+path);
  }};
  vm.runInNewContext(compile("services/profile.service.ts"),service);
  const download=service.exports.downloadProfileHistoryExport;
  assert.equal(await download("csv","all"),"requested");
  assert.equal(lastNative.url,"https://api.example/api/profile/history/export-download?ticket="+ticket);
  assert.equal(lastNative.file_name,"EFHC_all_2026-12-28.csv");
  assert.equal(await download("xlsx","bonuses"),"requested");
  assert.equal(lastNative.file_name,"EFHC_bonuses_2026-12-28.xlsx");
  nativeMode="cancel";
  assert.equal(await download("csv","all"),"cancelled");
  assert.equal(anchorClicks+openLinks,0);
  nativeMode="throw";
  await assert.rejects(download("csv","all"),/FILE_DOWNLOAD_NATIVE_FAILED/);
  const beforeRetry=requests;
  // No automatic second adapter; an explicit same-scope click uses the same ticket.
  assert.equal(openLinks,0);
  assert.equal(await download("csv","all"),"requested");
  assert.equal(requests,beforeRetry);
  assert.equal(openLinks,1);
  assert.equal(lastBrowser,"https://api.example/api/profile/history/export-download?ticket="+ticket);
  nativeMode="accept";
  changeOwner=true;
  const sentBefore=nativeCalls;
  assert.equal(await download("csv","all"),"session_changed");
  assert.equal(nativeCalls,sentBefore);
  changeOwner=false;
  origin="https://evil.example";
  await assert.rejects(download("csv","all"),/profile_history_export_invalid_origin/);
  origin="https://api.example";
  malformed=true;
  await assert.rejects(download("csv","all"),/FILE_DOWNLOAD_GRANT_INVALID/);
  malformed=false;
  nativeMode="hold";
  const first=download("csv","all");
  await new Promise(resolve=>setImmediate(resolve));
  const requestsWhileHeld=requests;
  // ADMIN and USER share the same coordinator, not their authorization data.
  assert.equal(await helper.exports.runPreparedDownload("admin:test",()=>true,async()=>{
    throw new Error("Concurrent prepare must not run");
  }),"busy");
  assert.equal(await download("xlsx","all"),"busy");
  assert.equal(requests,requestsWhileHeld);
  heldCallback(true);
  assert.equal(await first,"requested");
  telegram=false;
  assert.equal(await download("csv","all"),"requested");
  assert.equal(anchorClicks,1);
  assert.equal(lastBrowser,"https://api.example/api/profile/history/export-download?ticket="+ticket);
  actor=null;
  const finalCalls=requests;
  await assert.rejects(download("csv","all"),/profile_history_export_auth_required/);
  assert.equal(requests,finalCalls);
});

test("USER and Admin share one coordinator, not tickets or authority", ()=>{
  const service=read("services/profile.service.ts");
  const admin=read("services/adminLogExport.service.ts");
  const coordinator=read("lib/preparedFileDownload.ts");
  assert.match(service,/runPreparedDownload\(`user:/);
  assert.match(admin,/runPreparedDownload\("admin:"/);
  assert.match(service,/getAuthSessionRevision\(\) === revision/);
  assert.match(admin,/captureAdminSession\(\)/);
  assert.match(coordinator,/accepted === true \? "requested" : accepted === false \? "cancelled" : "unknown"/);
  assert.doesNotMatch(coordinator,/telegramConfirm|showConfirm|showPopup|window\.confirm|ConfirmationDialog/);
});
