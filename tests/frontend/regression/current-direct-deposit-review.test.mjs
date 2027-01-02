import { compileTestSource } from "../helpers/test-compiler.mjs";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const file = (name) => readFileSync(new URL(name, import.meta.url), "utf8");
const source = file("../../../frontend/src/lib/ton/direct-deposit-review.ts");
const js = compileTestSource(source);
const mod = { exports: {} };
new Function("module", "exports", js)(mod, mod.exports);
const { formatNanoTon, createDirectDepositReview } = mod.exports;

const metadata = {
  purpose: "direct_efhc_jetton_deposit",
  asset: "EFHC",
  receiver_owner_address: "project-recipient-address",
  jetton_master_address: "verified-efhc-master",
  jetton_decimals: 8,
  forward_payload_text: "EFHC:GID:0000003101",
  fee_message_ton_amount: "50000000",
  forward_ton_amount: "1000000",
  memo_binding: "global_id",
};
const tx = {
  validUntil: 1_800_000_000,
  network: "-239",
  messages: [{ address: "sender-jetton-wallet-contract", amount: "50000000", payload: "real-TEP74-BOC" }],
};
const prepare = (options = {}) => createDirectDepositReview({
  tx,
  metadata,
  walletAddress: "owner-wallet",
  amountEfhc: "1.00000000",
  ...options,
});

test("TON attachment and forwarded amount use exact integer nanoTON, never float", () => {
  for (const [nano, expected] of [
    ["0", "0"], ["1", "0.000000001"], ["50000000", "0.05"],
    ["1000000000", "1"], ["1234567890", "1.23456789"],
    ["123456789012345678901234567890", "123456789012345678901.23456789"],
  ]) assert.equal(formatNanoTon(nano), expected);
  for (const invalid of ["-1", "0.01", "1e8", "", " 1", "NaN"]) {
    assert.throws(() => formatNanoTon(invalid), /INVALID_TON_ATTACHMENT/);
  }
});

test("review shows actual EFHC, project recipient and Jetton contract distinctly", () => {
  const result = prepare();
  assert.equal(result.amountEfhc, "1.00000000");
  assert.equal(result.receiverAddress, metadata.receiver_owner_address);
  assert.equal(result.executionContractAddress, tx.messages[0].address);
  assert.notEqual(result.receiverAddress, result.executionContractAddress);
  assert.equal(result.jettonMasterAddress, metadata.jetton_master_address);
  assert.equal(result.memo, "EFHC:GID:0000003101");
  assert.equal(result.attachedTon, "0.05");
  assert.equal(result.forwardedTon, "0.001");
  assert.equal(result.network, "TON Mainnet");
  assert.equal(result.expiresAt, tx.validUntil);
  assert.equal("actualNetworkFeeTon" in result, false,
    "review must never invent a confirmed gas fee");
});

test("review cannot show mismatched wallet request or invalid on-chain metadata", () => {
  assert.throws(() => prepare({
    tx: { ...tx, messages: [{ ...tx.messages[0], amount: "40000000" }] },
  }), /DIRECT_DEPOSIT_REVIEW_INVALID/);
  assert.throws(() => prepare({
    metadata: { ...metadata, forward_ton_amount: "60000000" },
  }), /DIRECT_DEPOSIT_REVIEW_INVALID/);
  assert.throws(() => prepare({
    metadata: { ...metadata, forward_payload_text: "wrong-owner" },
  }), /DIRECT_DEPOSIT_REVIEW_INVALID/);
  for (const network of ["-888", "-3", undefined]) {
    assert.throws(() => prepare({tx: { ...tx, network }}), /DIRECT_DEPOSIT_REVIEW_INVALID/);
  }
  assert.throws(() => prepare({
    tx: { ...tx, messages: [] },
  }), /DIRECT_DEPOSIT_REVIEW_INVALID/);
});

test("validated transfer is prepared in the background; reference dialog delegates approval to the wallet", () => {
  const component = file("../../../frontend/src/components/DepositModal.tsx");
  const originalSend = component.indexOf("const sendPreparedDirectDeposit = useCallback(");
  const reviewMarkup = component.indexOf('data-direct-deposit-review="ready"');
  const action = component.indexOf('data-direct-deposit-action="send-efhc-jetton"');
  assert.ok(originalSend >= 0 && reviewMarkup === -1 && action > originalSend);
  assert.match(component, /const review = createDirectDepositReview\(/);
  assert.match(component, /setPreparedDeposit\(\{\s*tx,\s*review,/);
  assert.match(component, /window\.setTimeout\(\(\) => \{\s*void prepareDirectEfhcDeposit\(\);/);
  assert.match(component, /disabled=\{transactionPhase === "signing" \|\| manualStatusRequested \|\| walletOpened\}/);
  assert.doesNotMatch(component, /data-direct-deposit-review-(?:attached|fee|recipient)=/);
  assert.match(component, /wallet\.proof_verified === true/);
  assert.match(component, /sameTonAddress\(walletAddress, wallet\.wallet_address\)/);
  assert.match(component, /disabled=\{!transferActionEnabled\}/);
  assert.doesNotMatch(component, /assertDirectDepositFunds|resolveSenderJettonBalance|direct-deposit-funds/);
  assert.doesNotMatch(component, /router\.push|useRouter/);
  const layout = file("../../../frontend/src/components/Layout.tsx");
  assert.match(component, /data-direct-deposit-entry="wallet-provider"/);
  assert.doesNotMatch(component, /data-direct-deposit-action="choose-wallet"/);
  assert.match(component, /referenceLayout="deposit"/);
  assert.match(component, /depositCreditD8\(creditAmount\)/);
  assert.doesNotMatch(component, /routePrimaryWalletExecution/);
  assert.match(component, /useState\("100\.00000000"\)/);
  assert.doesNotMatch(component, /data-direct-deposit-action="edit-amount"/);
  assert.match(component, /void sendTransaction\(ready\.tx\)\.then\(/);
  assert.doesNotMatch(component.slice(originalSend, component.indexOf("async function sendDirectEfhcDeposit",originalSend)),
    /await (?:openDeposit|buildEfhcDirectDepositTx|sendTransaction)/);
});

test("OWNER: no manual verification screen or polling inside direct deposit dialog", () => {
  const component = file("../../../frontend/src/components/DepositModal.tsx");
  assert.doesNotMatch(component, /checkDepositOnChain|useDirectDepositStatus|runSharedDepositCheck|check-status|statusQ/);
  assert.match(component, /setManualStatusRequested\(true\);/);
  assert.doesNotMatch(component, /noticeKey|showNotice|restoreDepositWallet|retry-preparation|restore-wallet/);
  assert.match(component, /data-direct-deposit-action="send-efhc-jetton"/);
  assert.match(component, /data-direct-deposit-amount="efhc-jetton"/);
});

test("official wallet confirmation portal stays interactive during EFHC modal background inert", () => {
  const modal = file("../../../frontend/src/components/ui/Modal.tsx");
  assert.match(modal, /child\.id !== OFFICIAL_WALLET_ROOT_ID/);
  assert.match(modal, /if \(officialWalletOwnsInteraction\(document\)\) return;/);
  assert.doesNotMatch(modal, /data-tc-|tc-widget-root/);
  const boundary = file("../../../frontend/src/lib/wallet-provider/officialOverlay.ts");
  assert.match(boundary, /root\.contains\(doc\.activeElement\)/);
  assert.match(boundary, /\[role="dialog"\]\[aria-modal="true"\]/);
  assert.match(modal, /element\.setAttribute\("inert", ""\)/);
  assert.match(modal, /modalBackgroundInertSnapshots\.delete\(element\)/);
  const provider = file("../../../frontend/src/lib/wallet-provider/WalletProvider.tsx");
  assert.match(provider, /OfficialTonConnectProvider/);
  assert.match(provider, /modals:\s*"all"/);
});



test("only two dialog actions; Transfer connects or prepares, while exact fresh binding may continue original click", async () => {
  const src = file("../../../frontend/src/components/DepositModal.tsx");
  const from = src.indexOf("async function sendDirectEfhcDeposit()");
  const to = src.indexOf("  // Only the exact freshly server-bound", from);
  const handler = src.slice(from, to);
  const calls = [];
  const run = (overrides = {}) =>
    new Function("scope", `with(scope){${handler}; return sendDirectEfhcDeposit;}`)({
      transferActionEnabled:true, transferReady:true, preparedDeposit:{},
      sendInProgress:{current:false}, walletRequestInProgress:{current:false},
      walletsMe:{data:{wallets:[]},isError:false,refetch:async()=>calls.push("refresh")},
      verifiedSessionReady:true, creditAmount:"100", props:{onCancelIntent:()=>{},onRequestWallet:async (mode,amount)=>{assert.equal(amount,"100");calls.push("connect:"+mode);}},
      setOpeningWallet:()=>{}, setPreparationFailures:()=>{},
      prepareDirectEfhcDeposit:async()=>calls.push("prepare"),
      sendPreparedDirectDeposit:()=>calls.push("send"),
      ...overrides,
    })();
  await run({transferActionEnabled:false});
  await run({sendInProgress:{current:true}});
  await run({transferReady:false,preparedDeposit:null,verifiedSessionReady:false});
  await run({transferReady:false,preparedDeposit:null,verifiedSessionReady:false,
    walletsMe:{data:{wallets:[{is_active:true,is_primary:true,proof_verified:true}]},isError:false}});
  await run({transferReady:false,preparedDeposit:null,verifiedSessionReady:false,
    walletsMe:{data:{wallets:[{is_active:true,is_primary:true,proof_verified:false}]},isError:false}});
  await run({transferReady:false,preparedDeposit:null});
  await run();
  assert.deepEqual(calls,["connect:binding","connect:execution_fallback","connect:binding","prepare","send"]);
  assert.deepEqual([...src.matchAll(/data-direct-deposit-action="([^"]+)"/g)].map(m=>m[1]),["send-efhc-jetton","cancel"]);
  assert.doesNotMatch(src,/restoreDepositWallet|onConnectWallet|onResumeWallet|retry-preparation|restore-wallet/);
});

test("header Wallet uses management for linked accounts, not Add wallet", async () => {
  const layout = file("../../../frontend/src/components/Layout.tsx");
  const from=layout.indexOf("function openHeaderWallet()");
  const to=layout.indexOf("async function disconnectWalletSession()",from);
  const code=layout.slice(from,to);
  const calls=[];
  let revision=1;
  const run=(wallets,extra={})=>new Function("scope", `with(scope){${code}; return openHeaderWallet;}`)({
    walletsMe:{data:{wallets},isFetching:false,isError:false,...extra},walletSession:null,
    globalId:"0000000088",walletLookup:{current:0},getAuthSessionRevision:()=>revision,
    profileWalletOptions:id=>({queryKey:["wallets_me",id]}),
    qc:{fetchQuery:async options=>{
      assert.deepEqual(options.queryKey,["wallets_me","0000000088"]);
      if (extra.fail) throw Error("unavailable");
      return {wallets};
    }},
    openProfile:(section)=>calls.push(section),openWalletConnect:()=>calls.push("connect"),
  })();
  await run([{is_active:true,proof_verified:true},{is_active:true,proof_verified:true}]);
  await run([], {isFetching:true});
  await run([]);
  assert.deepEqual(calls,["wallet","wallet","connect"]);
  await run([], {fail:true});
  const delayed=run([]);
  revision++;
  await delayed;
  assert.deepEqual(calls,["wallet","wallet","connect","wallet"]);
  assert.match(layout,/onOpenWallet=\{openHeaderWallet\}/);
  assert.doesNotMatch(layout,/onResumeWallet=\{resumeDepositWallet\}|resumeDepositWallet/);
});

test("OWNER: no pre-payment balance check, no custom notices, and no unapproved sends", () => {
  const src = file("../../../frontend/src/components/DepositModal.tsx");
  assert.doesNotMatch(src,/assertDirectDepositFunds|direct-deposit-funds|resolveSenderJettonBalance|noticeKey|showNotice|dismissedNotice|efhc-direct-deposit_notice-text|efhc-tonconnect-dismiss/);
  assert.match(src,/preparationFailures >= 3/);
  assert.match(src,/\[400, 2000, 5000\]\[preparationFailures\]/);
  assert.match(src,/caught instanceof WalletUserRejectedError[\s\S]*?caught\.explicitRpcRejection/);
  assert.match(src,/caught instanceof TonConnectNotDispatchedError/);
  assert.doesNotMatch(src,/if \(isUserRejected\(caught\)\)/);
  assert.match(src,/setManualStatusRequested\(true\);\s*setTransactionPhase\("error"\)/);
  assert.match(src,/!walletOpened && !manualStatusRequested/);
  assert.match(src,/void sendTransaction\(ready\.tx\)\.then\(/);
  assert.equal((src.match(/sendTransaction\(ready\.tx\)/g)||[]).length,1);
  const css = file("../../../frontend/src/styles/globals.css");
  assert.doesNotMatch(css,/\.efhc-user-direct-deposit-portal \.efhc-tonconnect-transaction > \.efhc-(?:direct-deposit_notice-text|tonconnect-dismiss)/);
});

test("official cancellation re-arms only unsigned preparation; unknown outcome locks resend; success signals Watcher once", async () => {
  const src = file("../../../frontend/src/components/DepositModal.tsx");
  const start = src.indexOf("const sendPreparedDirectDeposit = useCallback(");
  const end = src.indexOf("async function sendDirectEfhcDeposit()", start);
  const code = compileTestSource(src.slice(start,end), { format: "script" });
  class WalletUserRejectedError extends Error {
    constructor(explicitRpcRejection) {
      super("USER REJECTED");
      this.adapterId = "tonconnect";
      this.explicitRpcRejection = explicitRpcRejection;
    }
  }
  class TonConnectNotDispatchedError extends Error {}
  class WalletAdapterUnavailableError extends Error {
    constructor(adapterId) {
      super("WALLET_ADAPTER_UNAVAILABLE");
      this.adapterId = adapterId;
    }
  }
  const exercise = async (outcome, currentOwner = "0000001001", checkState = "checked", switchSession = false) => {
    const calls = [], state = {}, busy = {current:false};
    let revision = 1;
    const ready = {senderAddress:"owner", ownerGlobalId:"0000001001", amount:"100", tx:{validUntil:Math.floor(Date.now()/1000)+600}};
    const handler = new Function("scope", `with(scope){${code}; return sendPreparedDirectDeposit;}`)({
      useCallback:fn=>fn, verifiedSessionReady:true, sameTonAddress:(a,b)=>a===b,
      globalId:"0000001001", latestOwner:{current:currentOwner}, walletAddress:"owner", amount:"100", creditAmount:"100",
      sendInProgress:busy, queryClient:{}, getAuthSessionRevision:()=>revision,
      refreshConfirmedAccountBalance:(_client,owner,started,current)=>{
        if (owner==="0000001001" && started===revision && current()) calls.push("account-refresh");
      },
      isUserRejected:error=>error.message.includes("USER REJECTED"),
      WalletUserRejectedError, TonConnectNotDispatchedError, WalletAdapterUnavailableError,
      directDepositFailureCode:error=>error.message,
      setPreparedDeposit:value=>{state.prepared=value}, setTransactionPhase:value=>{state.phase=value},
      setPreparationFailures:value=>{state.failures=value}, setWalletOpened:value=>{state.opened=value},
      setManualStatusRequested:value=>{state.unknown=value},
      sendTransaction:()=>{calls.push("send");return outcome==="signed"?Promise.resolve({boc:"signed"}):Promise.reject(outcome);},
      recordTonConnectReceipt:()=>{calls.push("receipt");},
      notifyDirectDepositSubmitted:()=>{calls.push("watcher");if(switchSession) revision++;return Promise.resolve({state:checkState})},
    });
    handler(ready); handler(ready);
    await new Promise(resolve=>setImmediate(resolve));
    return {calls,state,busy:busy.current};
  };
  const cancelled=await exercise(new WalletUserRejectedError(true));
  assert.deepEqual(cancelled.calls,["send"]);
  assert.equal(cancelled.state.phase,"idle");
  assert.equal(cancelled.state.prepared,null);
  assert.equal(cancelled.state.failures,0);
  assert.equal(cancelled.busy,false);
  for (const error of [new TonConnectNotDispatchedError(), new WalletAdapterUnavailableError("tonconnect")]) {
    const undispatched=await exercise(error);
    assert.deepEqual(undispatched.calls,["send"]);
    assert.equal(undispatched.state.phase,"idle");
    assert.equal(undispatched.state.unknown,undefined);
  }
  for (const error of [
    new WalletUserRejectedError(false),
    new Error("USER REJECTED"),
    new Error("TONCONNECT_OUTCOME_UNKNOWN"),
    new Error("WALLET_INSUFFICIENT_FUNDS"),
    new Error("TONCONNECT_BAD_REQUEST"),
    new Error("TONCONNECT_SESSION_UNAVAILABLE"),
  ]) {
    const ambiguous=await exercise(error);
    assert.deepEqual(ambiguous.calls,["send"]);
    assert.equal(ambiguous.state.phase,"error");
    assert.equal(ambiguous.state.unknown,true);
  }
  const signed=await exercise("signed");
  assert.deepEqual(signed.calls,["send","receipt","watcher","account-refresh"]);
  assert.equal(signed.state.opened,true);
  assert.equal(signed.state.phase,"signed");
  for (const checkState of ["busy","cooldown"]) {
    assert.deepEqual((await exercise("signed","0000001001",checkState)).calls,["send","receipt","watcher"]);
  }
  assert.deepEqual((await exercise("signed","0000001001","checked",true)).calls,["send","receipt","watcher"]);
  const switched=await exercise("signed","0000001002");
  assert.deepEqual(switched.calls,["send"]);
});
