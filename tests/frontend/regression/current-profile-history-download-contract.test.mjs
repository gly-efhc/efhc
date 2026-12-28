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

test("USER export validates scoped grants and sends Telegram documents, or downloads in one browser click", async()=>{
  let actor="Bearer fixture-A",revision=1,requests=0,anchorClicks=0;
  let origin="https://api.example",changeOwner=false,malformed=false,telegram=true,hold=false,release;
  let failure=null,lastBrowser,lastFilename,paidPolicy=false,confirmCalls=0,paidRequests=0;
  const feedback=[],ticket="A".repeat(43);
  const globals={URL,URLSearchParams,process:{env:{NEXT_PUBLIC_EFHC_DATA_SOURCE:"demo_backend"}},
    CustomEvent:class {constructor(type,options){this.type=type;this.detail=options.detail;}},
    window:{setTimeout,clearTimeout,location:{origin:"https://app.example"},dispatchEvent:e=>feedback.push(e.detail)},
    document:{createElement(){return {click(){anchorClicks++;lastBrowser=this.href;lastFilename=this.download;},remove(){}};},
      body:{appendChild(){}}}};
  const helper={...globals,exports:{},require(path){
    if(path==="./telegram")return {isTelegramMiniApp:()=>telegram};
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
    if(path==="../lib/idempotency")return {newIdempotencyKey:()=> "confirmed-export-fixture-key"};
    if(path==="../lib/preparedFileDownload")return helper.exports;
    if(path==="../data/transport")return {async transportRawRequest(path,method,options){
      assert.equal(options.beforeSend(),true);
      const url=new URL(path,origin);
      if(method==="GET"){
        assert.equal(url.pathname,"/profile/history/export-policy");
        return new Response(JSON.stringify({free:!paidPolicy,amount_efhc:paidPolicy?"1.00000000":"0.00000000",next_free_at:paidPolicy?"2027-01-27T15:30:00Z":null}),{headers:{"content-type":"application/json"}});
      }
      assert.equal(method,"POST");
      assert.equal(url.pathname,"/profile/history/export-ticket");
      assert.equal(url.searchParams.has("global_id"),false);
      const category=url.searchParams.get("category"),format=url.searchParams.get("format");
      assert.equal(url.searchParams.get("delivery"),telegram?"telegram":"browser");
      if(url.searchParams.get("pay")==="true"){
        assert.equal(options.idempotencyKey,"confirmed-export-fixture-key");paidRequests++;
      }
      requests++;
      if(hold)await new Promise(resolve=>{release=resolve;});
      const filename=`EFHC_${category}_2026-12-28.${format}${format==="csv"?".zip":""}`;
      const payload=failure?{detail:failure}:telegram?{delivery:"telegram",filename:malformed?"other.csv":filename}
          :{ticket:malformed?"bad":ticket,filename};
      const result=new Response(JSON.stringify(payload),{status:failure?429:200,headers:{"content-type":"application/json"}});
      Object.defineProperty(result,"url",{value:origin+"/api"+path});
      if(changeOwner){actor="Bearer fixture-B";revision++;}
      return result;
    }};
    throw new Error("Unexpected module "+path);
  }};
  vm.runInNewContext(compile("services/profile.service.ts"),service);
  const download=service.exports.downloadProfileHistoryExport;
  assert.equal(await download("csv","all"),"telegram_sent");
  assert.equal(await download("xlsx","bonuses"),"telegram_sent");
  assert.equal(anchorClicks,0);
  assert.deepEqual(feedback.map(x=>x.stage),["waiting","sent","waiting","sent"]);
  changeOwner=true;
  const before=feedback.filter(x=>x.stage==="sent").length;
  assert.equal(await download("csv","all"),"session_changed");
  assert.equal(feedback.filter(x=>x.stage==="sent").length,before);
  changeOwner=false;
  origin="https://evil.example";
  await assert.rejects(download("csv","all"),/profile_history_export_invalid_origin/);
  origin="https://api.example";
  malformed=true;
  await assert.rejects(download("csv","all"),/FILE_DOWNLOAD_GRANT_INVALID/);
  malformed=false;
  hold=true;
  const first=download("csv","all");
  await new Promise(resolve=>setImmediate(resolve));
  const requestsWhileHeld=requests;
  assert.equal(await helper.exports.runPreparedDownload("admin:test",()=>true,async()=>{
    throw new Error("Concurrent prepare must not run");
  }),"busy");
  assert.equal(await download("xlsx","all"),"busy");
  assert.equal(requests,requestsWhileHeld);
  release();hold=false;
  assert.equal(await first,"telegram_sent");
  telegram=false;
  assert.equal(await download("csv","all"),"requested");
  assert.equal(anchorClicks,1);
  assert.equal(lastFilename,"EFHC_all_2026-12-28.csv.zip");
  assert.equal(lastBrowser,"https://api.example/api/profile/history/export-download?ticket="+ticket);
  assert.equal(await download("xlsx","bonuses"),"requested");
  assert.equal(lastFilename,"EFHC_bonuses_2026-12-28.xlsx");
  paidPolicy=true;
  const priorPaidRequests=requests;
  assert.equal(await download("csv","all",async date=>{confirmCalls++;assert.equal(date,"2027-01-27T15:30:00Z");return false;}),"cancelled");
  assert.equal(requests,priorPaidRequests);
  assert.equal(await download("csv","all",async()=>{confirmCalls++;return true;}),"requested");
  assert.equal(confirmCalls,2);
  assert.equal(paidRequests,1);
  failure="JOURNAL_EXPORT_INSUFFICIENT_FUNDS";
  await assert.rejects(download("csv","all",async()=>true),/JOURNAL_EXPORT_INSUFFICIENT_FUNDS/);
  assert.equal(anchorClicks,3);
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
  assert.match(coordinator,/delivery !== "browser"/);
  assert.match(coordinator,/return "telegram_sent"/);
  assert.doesNotMatch(coordinator,/downloadFile\(|openLink\(/);
  assert.doesNotMatch(coordinator,/telegramConfirm|showConfirm|showPopup|window\.confirm|ConfirmationDialog/);
});


test("journal payment confirmation cannot be disabled by general confirmation settings",()=>{
  const layout=read("components/Layout.tsx");
  assert.match(layout,/if \(kind === "journal-export"\) return await confirmOperation[\s\S]*?if \(!props.settings.confirm_actions\)/);
  assert.match(read("features/profile/WebProfilePage.tsx"),/"journal-export", t\("history.export_payment_title"\)/);
  assert.match(read("pages/withdraw.tsx"),/"journal-export", t\("history.export_payment_title"\)/);
});
