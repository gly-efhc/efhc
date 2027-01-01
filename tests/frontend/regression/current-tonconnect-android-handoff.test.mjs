import { compileTestSource } from "../helpers/test-compiler.mjs";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = (name) => readFileSync(new URL(name, import.meta.url), "utf8");
const loadTs = (code, mockRequire = () => {
  throw new Error("Unexpected runtime import in isolated TON Proof test");
}) => {
  const js = compileTestSource(code);
  const mod = { exports: {} };
  new Function("module", "exports", "require", js)(mod, mod.exports, mockRequire);
  return mod.exports;
};

const canonical = loadTs(source("../../../frontend/src/lib/ton/ton-proof-challenge.ts"));
const pending = loadTs(
  source("../../../frontend/src/lib/ton/ton-proof-handoff.ts"),
  (id) => {
    assert.equal(id, "./ton-proof-challenge");
    return canonical;
  },
);
const storage = () => {
  const data = new Map();
  return {
    getItem(key) { return data.get(key) ?? null; },
    setItem(key, value) { data.set(key, String(value)); },
    removeItem(key) { data.delete(key); },
    get size() { return data.size; },
  };
};
const owner = "0000003288";
const host = "gly-efhc.github.io";
const good = () => ({
  adapterId: "tonconnect",
  value: {
    domain: host,
    expires_at: new Date(Date.now() + 600_000).toISOString(),
    ton_proof_payload: "issued-by-backend",
    payload_token: "server-bound-proof-token",
  },
});

test("Android wallet handoff can reuse a valid server-issued proof only in its original tab and owner", () => {
  const tab = storage();
  const initial = good();
  pending.savePendingTonProof(tab, owner, host, initial);
  assert.deepEqual(pending.loadPendingTonProof(tab, owner, host), initial);
  assert.equal(pending.loadPendingTonProof(storage(), owner, host), null);
  pending.clearPendingTonProof(tab);
  assert.equal(tab.size, 0);
});

test("handoff never crosses a Global ID or hostname and drops malformed/expired challenges", () => {
  const tab = storage();
  pending.savePendingTonProof(tab, owner, host, good());
  assert.equal(pending.loadPendingTonProof(tab, "0000003289", host), null);
  assert.equal(tab.size, 0);
  pending.savePendingTonProof(tab, owner, host, good());
  assert.equal(pending.loadPendingTonProof(tab, owner, "other.example"), null);
  assert.equal(tab.size, 0);
  pending.savePendingTonProof(tab, owner, host, {
    ...good(), value: { ...good().value, expires_at: new Date(Date.now() + 1_000).toISOString() },
  });
  assert.equal(tab.size, 0, "nearly-expired proofs must not be persisted");
  pending.savePendingTonProof(tab, "invalid", host, good());
  assert.equal(tab.size, 0);
});

test("handoff accepts unavailable sessionStorage without a blocked wallet connect", () => {
  pending.savePendingTonProof(null, owner, host, good());
  assert.equal(pending.loadPendingTonProof(null, owner, host), null);
  pending.clearPendingTonProof(null);
});

test("React only restores pending proof for a live SDK session and backend still verifies", () => {
  const layout = source("../../../frontend/src/components/Layout.tsx");
  const ton = source("../../../frontend/src/lib/tonconnect.ts");
  const helper = source("../../../frontend/src/lib/ton/ton-proof-handoff.ts");
  assert.match(layout, /loadPendingTonProof\(/);
  assert.match(layout, /savePendingTonProof\(/);
  assert.match(layout, /if \(!globalId \|\| !restoreSettled \|\| !walletSession \|\| hasBoundWallet/);
  assert.match(layout, /walletSession\.raw[\s\S]*?connectItems\?\.tonProof\?\.proof/);
  assert.match(layout, /bindWallet\(effectiveProof\)/);
  assert.match(layout, /recoverSignedBindingProof\(walletSession.raw, window.location.hostname\)/);
  assert.match(ton, /bindVerifiedTonConnectWallet/);
  assert.match(ton, /requireGenesisWalletNetwork/);
  assert.doesNotMatch(helper, /localStorage|walletStateInit|signature:|privateKey/);
  assert.match(helper, /window\.sessionStorage/);
});

test("Profile Wallet click cannot pass React event as a non-binding TonConnect mode", () => {
  const wallet = source("../../../frontend/src/components/profile/ProfileWalletSection.tsx");
  const layout = source("../../../frontend/src/components/Layout.tsx");
  const profile = source("../../../frontend/src/features/profile/WebProfilePage.tsx");
  assert.match(wallet, /onClick=\{\(\) => props\.onConnect\("binding"\)\}/);
  assert.doesNotMatch(wallet, /onClick=\{props\.onConnect\}/);
  assert.match(profile, /onConnect=\{ctx\.openWalletConnect\}/);
  assert.match(layout, /const bindingMode = mode !== "execution_fallback";/);
  const connectStart = layout.indexOf("async function openWalletConnect(");
  const connectEnd = layout.indexOf("async function disconnectWalletSession()", connectStart);
  const connect = layout.slice(connectStart, connectEnd);
  assert.match(connect, /bindingMode\s*\? await prepareProof\(\)/);
  assert.match(connect, /if \(bindingMode && !prepared\)/);
  assert.ok(connect.indexOf("await prepareProof()") < connect.indexOf("await disconnectWallet()"));
  assert.match(connect, /if \(walletSession && !allowSessionReplacement\)/);
  assert.doesNotMatch(connect, /mode === "binding"/);
});

test("production DepositModal callback cannot replace a live SDK session", () => {
  const layout = source("../../../frontend/src/components/Layout.tsx");
  assert.match(layout, /onRequestWallet=\{openDirectDepositWallet\}/);
  const direct = layout.slice(layout.indexOf("async function openDirectDepositWallet"), layout.indexOf("function claimDirectContinuation"));
  assert.match(direct, /requestNativeUnverifiedAddWallet/);
  assert.doesNotMatch(direct, /disconnectWallet\(|wallet.primary_mismatch/);
});

test("temporary binding uncertainty cannot invite or perform replacement", () => {
  const layout=source("../../../frontend/src/components/Layout.tsx");
  const providers=source("../../../frontend/src/features/profile/AccountProviders.tsx");
  const wallet=source("../../../frontend/src/components/profile/ProfileWalletSection.tsx");
  const profile=source("../../../frontend/src/features/profile/WebProfilePage.tsx");
  assert.match(layout,/if \(!bindingTruthKnown\) \{[\s\S]*?setConnectionPhase\("restoring"\)/);
  const phase=layout.slice(layout.indexOf('if (!restoreSettled) {'),layout.indexOf('}, [bindingTruthKnown, hasBoundWallet'));
  assert.doesNotMatch(phase,/wallet\.restore_requires_proof/);
  assert.match(phase,/wallet\.session_connected/);
  assert.match(layout,/if \(mode === undefined && restoreSettled && walletSession\)/);
  assert.match(providers,/!props\.hasVerifiedWallet && \(props\.walletStatusPending \|\| props\.walletStatusUnavailable\)/);
  assert.match(profile,/walletStatusPending=\{walletsQ\.isFetching \|\| \(!walletsQ\.data && !walletsQ\.isError\)\}/);
  assert.match(wallet,/props\.sessionConnected \? t\("portal\.browser_shop\.change_wallet"\)/);
});

test("all live-wallet replacement entry points require deliberate approval", () => {
  const layout=source("../../../frontend/src/components/Layout.tsx");
  const login=layout.slice(layout.indexOf("async function openWalletLogin"),layout.indexOf("useEffect(() => {\n    if (!accountLogin ||"));
  const admin=layout.slice(layout.indexOf("async function openAdminPayoutWallet"),layout.indexOf("async function connectHeaderPayoutWallet"));
  const binding=layout.slice(layout.indexOf("async function openWalletConnect"),layout.indexOf("function openHeaderWallet"));
  assert.ok(login.indexOf("await confirmWalletReplacement(scope)")>=0);
  assert.ok(login.indexOf("await confirmWalletReplacement(scope)")<login.indexOf("await beginTonAccountLogin"));
  assert.ok(admin.indexOf("await confirmWalletReplacement(scope)")>=0);
  assert.ok(admin.indexOf("await confirmWalletReplacement(scope)")<admin.indexOf("await disconnectWallet"));
  assert.ok(binding.indexOf("await confirmWalletReplacement(scope)")>=0);
  assert.ok(binding.indexOf("await confirmWalletReplacement(scope)")<binding.indexOf("await disconnectWallet"));
});

test("failed proof preflight and deposit action preserve live SDK session; replacement requires approval", async () => {
  const layout = source("../../../frontend/src/components/Layout.tsx");
  const begin = layout.indexOf("async function openWalletConnect(");
  const end = layout.indexOf("  // Explicit Add survives", begin);
  assert.ok(end > begin, "extract only the existing action, not the new React effect");
  const helperStart = layout.indexOf("function captureWalletActionScope()");
  const helperEnd = layout.indexOf("// An explicit account login", helperStart);
  assert.ok(helperStart >= 0 && helperEnd > helperStart, "scope guard must exist");
  const code = layout.slice(helperStart,helperEnd)+"\n"+layout.slice(begin,end);
  const calls = [];
  const compiled = compileTestSource(code, { format: "script" });
  const make = ({proof={value:"proof"}, approved=true, known=true, accountLogin=null, preparing=false, restoring=false, changeOnConfirm=false, changeOnProof=false, live=true, native=false, reserve=false}={}) => {
    const raw=live?{sessionId:"original"}:null;
    const currentWalletAction={current:{owner:"0000003288",route:native?"/web-profile":"/legacy-fixture",address:live?"live":null,raw,adapter:"tonconnect",restored:!restoring,modalOpened:false}};
    return new Function("scope", `with(scope){${compiled}; return openWalletConnect;}`)({
      router:{pathname:native?"/web-profile":"/legacy-fixture"},props:{isAdmin:false},
      isDemoGuestSession:()=>false,activeAdapterId:"tonconnect",nativeWalletNavigation:{current:false},
      nativeBoot:{ready:null},nativeScopeOptions:async()=>{calls.push("scope");return {currentScope:()=>true};},
      observedLegacyWallet:()=>({slotId:"legacy",address:"live",connected:true,chain:"-239"}),
      requestNativeAddWallet:async()=>{calls.push("reserve");return reserve;},
      accountLogin, accountLoginPreparation:{current:preparing},restoreSettled:!restoring,providerModalOpened:false,
      openProfile:()=>calls.push("wallet-profile"),
      authSession:{status:"authenticated",context:{global_id:"0000003288"}},globalId:"0000003288",
      getAuthAuthorizationHeader:()=>"Bearer fixture",getAuthSessionRevision:()=>1,walletSession:live?{address:"live",raw}:null,
      currentWalletAction, qc:{getQueryState:()=>known?{status:"success",fetchStatus:"idle",data:{wallets:[]}}:{status:"pending",fetchStatus:"fetching"}},
      queryKeys:{profile:{wallets:id=>["wallets",id]}},
      setWalletHint:()=>{},toast:()=>{},t:key=>key,reconcileTelegramNativeButtons:()=>{},
      setWalletModalOpened:()=>{},setConnectionPhase:()=>{},setProofState:()=>{},
      setProofAccepted:()=>{},bindingAttemptRef:{current:""},
      beginAdminPayoutConnection:async()=>{calls.push("transport-only");},
      confirmOperation:async()=>{calls.push("confirm");if(changeOnConfirm)currentWalletAction.current=changeOnConfirm==="raw"?{...currentWalletAction.current,raw:{sessionId:"replacement"}}:{...currentWalletAction.current,address:"other"};return approved;},
      prepareProof:async()=>{calls.push("prepare");if(changeOnProof)currentWalletAction.current=changeOnProof==="raw"?{...currentWalletAction.current,raw:{sessionId:"replacement"}}:{...currentWalletAction.current,address:"other"};return proof;},
      disconnectWallet:async()=>{calls.push("disconnect");},connectWallet:async()=>{calls.push("open");},
      savePendingTonProof:()=>{},clearPendingTonProof:()=>{},transientAdminPayout:{current:false},browserTonProofStorage:()=>null,window:{location:{hostname:"fixture",reload:()=>calls.push("reload")}},
    });
  };
  await make({accountLogin:{challenge:"login"}})("binding");
  await make({preparing:true})("binding");
  assert.deepEqual(calls,[], "account login must exclude concurrent wallet binding");
  await make({restoring:true})("binding");
  assert.deepEqual(calls,["wallet-profile"]);
  calls.length=0;
  await make()("binding",false);
  await make()("execution_fallback",false);
  assert.deepEqual(calls,[], "deposit cannot request replacement");
  await make({known:false})("binding");
  assert.deepEqual(calls,[], "unknown binding cannot request proof");
  await make({approved:false})("binding");
  assert.deepEqual(calls,["confirm"]);
  calls.length=0;
  await make({changeOnConfirm:true})("binding");
  assert.deepEqual(calls,["confirm"], "new wallet scope invalidates approval");
  calls.length=0;
  await make({changeOnConfirm:"raw"})("binding");
  assert.deepEqual(calls,["confirm"], "new SDK session with same address invalidates approval");
  calls.length=0;
  await make({proof:null})("binding");
  assert.deepEqual(calls,["confirm","prepare"]);
  calls.length=0;
  await make({changeOnProof:true})("binding");
  assert.deepEqual(calls,["confirm","prepare"], "wallet changed during proof preflight");
  calls.length=0;
  await make({changeOnProof:"raw"})("binding");
  assert.deepEqual(calls,["confirm","prepare"], "new SDK session with same address during proof preflight");
  calls.length=0;
  await make()("binding");
  assert.deepEqual(calls,["confirm","prepare","disconnect","open"]);
  calls.length=0;
  await make({live:false})("execution_fallback",false);
  assert.deepEqual(calls,["transport-only"], "verified primary reconnect does not request binding proof");
  calls.length=0;
  await make({native:true,reserve:false})("binding");
  assert.deepEqual(calls,["scope","reserve"], "failed explicit native slot reservation must preserve working SDK");
  calls.length=0;
  await make({native:true,reserve:true})("binding");
  assert.deepEqual(calls,["scope","reserve","reload"], "native Add enters verified empty slot without old SDK disconnect");
});

test("Admin replacement and wallet login both preserve the live transport when approval is refused or obsolete", async () => {
  const layout=source("../../../frontend/src/components/Layout.tsx");
  const helperStart=layout.indexOf("function captureWalletActionScope()");
  const helperEnd=layout.indexOf("// An explicit account login",helperStart);
  assert.ok(helperStart>=0 && helperEnd>helperStart);
  const loginStart=layout.indexOf("async function openWalletLogin");
  const loginEnd=layout.indexOf("\n  useEffect(() => {",loginStart);
  const adminStart=layout.indexOf("async function openAdminPayoutWallet");
  const adminEnd=layout.indexOf("async function connectHeaderPayoutWallet",adminStart);
  const code=compileTestSource(layout.slice(helperStart,helperEnd)+"\n"+layout.slice(loginStart,loginEnd)+"\n"+layout.slice(adminStart,adminEnd),{format:"script"});
  const exercise=async (route,approved,obsolete=false)=>{
    const calls=[];
    const raw={sessionId:"original"};
    const currentWalletAction={current:{owner:"0000003288",route,address:"live",raw,adapter:"tonconnect",restored:true,modalOpened:false}};
    const actions=new Function("scope",`with(scope){${code};return {openWalletLogin,openAdminPayoutWallet};}`)({
      currentWalletAction, getAuthSessionRevision:()=>1,getAuthAuthorizationHeader:()=>"Bearer fixture",
      getTelegramInitData:()=>"",props:{isAdmin:route==="admin"},
      currentAdminPayoutContext:{current:{route,allowed:true}},globalId:"0000003288",
      activeAdapterId:"tonconnect",walletSession:{address:"live",raw},restoreSettled:true,providerModalOpened:false,
      authSession:{status:"authenticated",context:{provider:route==="admin"?"telegram":"browser",global_id:"0000003288"}},
      accountLogin:null,accountLoginPreparation:{current:false},connectionPhase:"connected",connectionEndRevision:{current:0},
      transientAdminPayout:{current:false},bindingAttemptRef:{current:""},accountLoginAttempt:{current:""},
      t:key=>key,toast:()=>{},setProofState:()=>{},clearPendingTonProof:()=>{},browserTonProofStorage:()=>null,
      setAccountLogin:()=>{},setRegistrationProvider:()=>{},setRegistrationName:()=>{},setRegistrationError:()=>{},
      confirmOperation:async()=>{calls.push("confirm");if(obsolete)currentWalletAction.current=obsolete==="raw"?{...currentWalletAction.current,raw:{sessionId:"replacement"}}:{...currentWalletAction.current,address:"other"};return approved;},
      disconnectWallet:async()=>{calls.push("disconnect");},
      beginAdminPayoutConnection:async stillCurrent=>{assert.ok(stillCurrent());calls.push("transport");},
      beginTonAccountLogin:async stillCurrent=>{assert.ok(stillCurrent());calls.push("login-proof");return {};},
    });
    if(route==="admin")await actions.openAdminPayoutWallet(true);
    else await actions.openWalletLogin();
    return calls;
  };
  for(const route of ["admin","login"]){
    assert.deepEqual(await exercise(route,false),["confirm"]);
    assert.deepEqual(await exercise(route,true,true),["confirm"]);
    assert.deepEqual(await exercise(route,true,"raw"),["confirm"]);
  }
  assert.deepEqual(await exercise("admin",true),["confirm","disconnect","transport"]);
  assert.deepEqual(await exercise("login",true),["confirm","login-proof"]);
});
