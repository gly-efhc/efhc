import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import {createRequire} from "node:module";
import {fileURLToPath,pathToFileURL} from "node:url";

const require=createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("../../../frontend/package.json",import.meta.url));
const ts=require("typescript");
const root=fileURLToPath(new URL("src/",process.env.EFHC_FRONTEND_TEST_ROOT
  ? pathToFileURL(process.env.EFHC_FRONTEND_TEST_ROOT.replace(/\/$/,"")+"/") : new URL("../../../frontend/",import.meta.url)));
const owner="0000003001";
const unavailable=()=>Promise.reject(new TypeError("network"));
const denied=()=>Promise.reject(Object.assign(new Error("forbidden"),{status:403}));
function harness(fetch) {
  let now=Date.now();
  class Clock extends Date { static now(){ return now; } }
  const storage=()=>{ const m=new Map(); return {getItem:k=>m.get(k)??null,setItem:(k,v)=>m.set(k,String(v)),removeItem:k=>m.delete(k)}; };
  const win=new EventTarget();win.sessionStorage=storage();win.localStorage=storage();
  const context=vm.createContext({fetch,window:win,sessionStorage:win.sessionStorage,Date:Clock,Event,TypeError,Error,Promise,
    setTimeout:()=>1,clearTimeout:()=>{},console});
  const modules=new Map();
  function load(file) {
    if (!file.endsWith(".ts")) file+=".ts";
    file=path.resolve(root,file);
    if(modules.has(file))return modules.get(file).exports;
    const m={exports:{}};modules.set(file,m);
    const src=ts.transpileModule(fs.readFileSync(file,"utf8"),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText;
    vm.runInContext("(function(require,module,exports){"+src+"\n})",context,{filename:file})(
      name=>name.startsWith(".")?load(path.resolve(path.dirname(file),name)):require(name),m,m.exports);
    return m.exports;
  }
  const auth=load("lib/auth-session"),view=load("lib/adminViewState"),cache=load("lib/adminReadCache");
  function issue(char="A",ttl=60_000) {auth.storeAuthSession({access_token:char.repeat(64),token_type:"Bearer",expires_at:new Date(now+ttl).toISOString()});}
  const confirm=()=>view.rememberAdminView(owner,view.captureAdminSession());
  return {load,auth,view,cache,win,issue,confirm,advance:ms=>{now+=ms;}};
}
test("Admin offline display only follows live access and same-session confirmed reads",async()=>{
  const h=harness();h.issue();
  h.win.localStorage.setItem(h.cache.legacyAdminReadCacheKey+":"+owner,JSON.stringify({owner,values:{"/admin/users":{legacy:true}}}));
  assert.equal(h.view.cachedAdminView(owner),null);
  await assert.rejects(h.cache.readAdminDisplay(owner,"/admin/users",unavailable));
  assert.ok(h.confirm());
  await assert.rejects(h.cache.readAdminDisplay(owner,"/admin/users",unavailable));
  const result={ok:true};
  assert.equal(await h.cache.readAdminDisplay(owner,"/admin/users",async()=>result),result);
  assert.equal(await h.cache.readAdminDisplay(owner,"/admin/users",unavailable),result);
  assert.equal(h.view.cachedAdminView(owner),"readonly");
  assert.equal(h.view.cachedAdminView("0000003002"),null);
  assert.ok(!h.win.sessionStorage.getItem("efhc:admin-view"));
});
test("ReadOnly dispatches the original unsent command only after same-session live access",async()=>{
  const h=harness();h.issue();assert.ok(h.confirm());assert.ok(h.view.markAdminUnavailable(owner));
  let checks=0;
  assert.equal(await h.view.allowAdminCommand("/api/admin/bank/mint","POST",async()=>{checks++;return {global_id:owner,role:"admin"};}),true);
  assert.equal(checks,1);assert.equal(h.view.cachedAdminView(owner),"allowed");
  assert.equal(await h.view.allowAdminCommand("/admin/bank/mint","POST",async()=>{throw Error("unexpected recheck");}),true);
  h.view.markAdminUnavailable(owner);
  assert.equal(await h.view.allowAdminCommand("/admin/bank/mint","POST",async()=>null),false);
  assert.equal(h.view.cachedAdminView(owner),null);
});
test("same Global ID cannot reuse another lease/session or a delayed access response",async()=>{
  const h=harness();h.issue();h.confirm();
  await h.cache.readAdminDisplay(owner,"/admin/users",async()=>({old:true}));
  const prior=h.view.captureAdminSession();let finish;
  const pending=h.cache.readAdminDisplay(owner,"/admin/users",()=>new Promise(r=>{finish=r;}));
  h.issue("B");assert.equal(h.view.cachedAdminView(owner),null);
  assert.equal(h.view.rememberAdminView(owner,prior),false);
  assert.ok(h.confirm());finish({old:true});
  await assert.rejects(pending,/ADMIN_READ_CONTEXT_CHANGED/);
  await assert.rejects(h.cache.readAdminDisplay(owner,"/admin/users",unavailable));
});
test("server rejection and expiry invalidate display and stale access proofs",async()=>{
  const h=harness();h.issue();h.confirm();
  await h.cache.readAdminDisplay(owner,"/admin/users",async()=>({ok:true}));
  const pendingProof=h.view.captureAdminSession();
  await assert.rejects(h.cache.readAdminDisplay(owner,"/admin/users",denied));
  assert.equal(h.view.cachedAdminView(owner),null);
  assert.equal(h.view.rememberAdminView(owner,pendingProof),false);
  assert.ok(h.confirm());await assert.rejects(h.cache.readAdminDisplay(owner,"/admin/users",unavailable));
  h.advance(60_001);assert.equal(h.view.cachedAdminView(owner),null);
  assert.equal(h.view.markAdminUnavailable(owner),false);
  h.issue("C");h.confirm();h.auth.clearAuthSession("server_rejected");
  assert.equal(h.view.cachedAdminView(owner),null);
});
test("existing reset hook removes legacy disk cache and fences in-flight Admin reads",async()=>{
  const h=harness();h.issue();h.confirm();
  h.win.localStorage.setItem(h.cache.legacyAdminReadCacheKey+":"+owner,"legacy");
  await h.cache.readAdminDisplay(owner,"/admin/users",async()=>({ok:true}));
  let finish;
  const pending=h.cache.readAdminDisplay(owner,"/admin/users",()=>new Promise(r=>{finish=r;}));
  h.cache.clearAdminDisplaySnapshots();finish({late:true});
  await assert.rejects(pending,/ADMIN_DISPLAY_CLEARED/);
  assert.equal(h.win.localStorage.getItem(h.cache.legacyAdminReadCacheKey+":"+owner),null);
  assert.ok(h.auth.readAuthSession()); // Reset keeps the existing identity contract.
  await assert.rejects(h.cache.readAdminDisplay(owner,"/admin/users",unavailable));
});
test("non-transport errors must not be treated as an offline cache hit",async()=>{
  const h=harness();h.issue();h.confirm();
  await h.cache.readAdminDisplay(owner,"/admin/users",async()=>({ok:true}));
  await assert.rejects(h.cache.readAdminDisplay(owner,"/admin/users",()=>Promise.reject(Error("invalid response"))));
  assert.equal(h.view.cachedAdminView(owner),"allowed");
});

test("full display reset also removes reusable Admin query snapshots",()=>{
  const h=harness();h.issue();h.confirm();
  const {QueryClient}=require("@tanstack/react-query");
  const client=new QueryClient();
  const adminKey=[...h.cache.adminLinkedKeys.request("/admin/reports/overview"),owner,1,1,"confirmed-display"];
  client.setQueryData(adminKey,{old:true});
  client.setQueryData(["unrelated"],{keep:true});
  h.cache.clearAdminDisplaySnapshots(client);
  assert.equal(client.getQueryData(adminKey),undefined);
  assert.deepEqual(client.getQueryData(["unrelated"]),{keep:true});
  client.clear();
});

test("ReadOnly recovery requires a live grant for the original owner and session", async () => {
  for (const status of [502, 503, 504]) {
    const h = harness();
    h.issue();
    assert.ok(h.confirm());
    const path = "/admin/bonuses?limit=20&offset=20";
    const failure = async () => { throw Object.assign(new Error("down"), { status }); };
    await h.cache.readAdminDisplay(owner, path, async () => ({ old: true }));
    await assert.rejects(h.cache.readAdminDisplay(owner, path, failure, "live"), /down/);
    assert.equal(h.view.cachedAdminView(owner), "readonly");
    await h.view.revalidateAdminView(owner, failure);
    assert.equal(h.view.cachedAdminView(owner), "readonly");
    await h.view.revalidateAdminView(owner, async () => ({ global_id: owner, role: "admin" }));
    assert.equal(h.view.cachedAdminView(owner), "allowed");
    assert.ok(h.view.markAdminUnavailable(owner));
    await h.view.revalidateAdminView(owner, async () => ({ global_id: "0000003002", role: "admin" }));
    assert.equal(h.view.cachedAdminView(owner), null);
  }
});

test("A late recovery cannot restore another grant or override an access denial", async () => {
  for (const status of [401, 403]) {
    const h = harness();
    h.issue();
    h.confirm();
    h.view.markAdminUnavailable(owner);
    let finish;
    const pending = h.view.revalidateAdminView(owner, () => new Promise(resolve => { finish = resolve; }));
    await h.view.revalidateAdminView(owner, async () => { throw Object.assign(new Error("denied"), { status }); });
    assert.equal(h.view.cachedAdminView(owner), null);
    h.issue("B");
    h.confirm();
    h.view.markAdminUnavailable(owner);
    finish({ global_id: owner, role: "admin" });
    await pending;
    assert.equal(h.view.cachedAdminView(owner), "readonly");
  }
});

test("A production HTTP 401 revokes only the credential and revision that sent the request", async () => {
  let respond;
  const h = harness(() => new Promise(resolve => { respond = resolve; }));
  const { performProductionHttpRequest } = h.load("lib/api");
  h.issue();
  const read = (headers = {}) => performProductionHttpRequest("/admin/access", "GET", { headers });
  const reject = async request => {
    respond(new Response(null, { status: 401 }));
    await assert.rejects(request, { status: 401 });
  };
  const old = read();
  h.issue("B");
  await reject(old);
  assert.ok(h.auth.readAuthSession());
  await reject(read({ Authorization: "Bearer " + "C".repeat(64) }));
  assert.ok(h.auth.readAuthSession());
  await reject(read());
  assert.equal(h.auth.readAuthSession(), null);
});

test("NFT issuance uses the recovered Admin transport once and never repeats a failed POST", async () => {
  const h=harness();h.issue();h.confirm();h.view.markAdminUnavailable(owner);
  const {registerTransport}=h.load("data/transport");
  const {apiRequest}=h.load("lib/api");
  const route="/admin/shop/nft-requests/42/decision";
  const hash="ERERERERERERERERERERERERERERERERERERERERERE=";
  const body={decision:"issued",reason:"VIP NFT передан пользователю",delivery_tx_hash:hash};
  let attempts=0,checks=0,fail=false,changeSession=false;
  registerTransport({request:async(path,method,options)=>{
    if(path==="/admin/access"){
      checks++;
      return {global_id:owner,role:"admin"};
    }
    assert.equal(path,route);
    assert.equal(method,"POST");
    if(changeSession)h.issue("B");
    if(options.beforeSend && !options.beforeSend())throw Error("CONFIRMED_OPERATION_CONTEXT_CHANGED");
    attempts++;
    assert.equal(options.idempotencyKey,"fixture-vip-issuance-42");
    assert.deepEqual(options.body,body);
    if(fail)throw Error("uncertain transport outcome");
    return {ok:true,status:"APPROVED"};
  },requestRaw:async()=>{throw Error("unexpected raw transport");}});
  const options={body,idempotencyKey:"fixture-vip-issuance-42"};
  assert.equal((await apiRequest(route,"POST",options)).status,"APPROVED");
  assert.equal(attempts,1);assert.equal(checks,1);
  assert.ok(h.view.markAdminUnavailable(owner));fail=true;
  await assert.rejects(apiRequest(route,"POST",options),/uncertain transport outcome/);
  assert.equal(attempts,2);assert.equal(checks,2);
  assert.ok(h.view.markAdminUnavailable(owner));changeSession=true;fail=false;
  await assert.rejects(apiRequest(route,"POST",options),/CONFIRMED_OPERATION_CONTEXT_CHANGED/);
  assert.equal(attempts,2);assert.equal(checks,3);
});
