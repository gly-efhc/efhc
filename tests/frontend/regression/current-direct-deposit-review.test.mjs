import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const file = (name) => readFileSync(new URL(name, import.meta.url), "utf8");
const source = file("../../../frontend/src/lib/ton/direct-deposit-review.ts");
const js = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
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
  assert.throws(() => prepare({
    tx: { ...tx, network: "-888" },
  }), /DIRECT_DEPOSIT_REVIEW_INVALID/);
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
  assert.match(component, /t\("deposit\.direct_send_efhc"\)/);
  assert.doesNotMatch(component, /t\("deposit\.review_confirm"\)/);
  assert.match(component, /disabled=\{transactionPhase === "signing" \|\| manualStatusRequested\}/);
  assert.doesNotMatch(component, /data-direct-deposit-review-(?:attached|fee|recipient)=/);
  assert.match(component, /wallet\.proof_verified === true/);
  assert.match(component, /sameTonAddress\(walletAddress, wallet\.wallet_address\)/);
  assert.match(component, /async function restoreDepositWallet\(\)[\s\S]*?await props\.onConnectWallet\(\);/);
  assert.match(component, /disabled=\{!transferReady\}/);
  assert.doesNotMatch(component, /assertDirectDepositFunds|resolveSenderJettonBalance|direct-deposit-funds/);
  assert.doesNotMatch(component, /router\.push|useRouter/);
  const layout = file("../../../frontend/src/components/Layout.tsx");
  assert.match(layout, /onConnectWallet=\{\(\) => openWalletConnect\("binding", false\)\}/);
  assert.match(component, /walletConnectionPending \|\| walletConnectInProgress\.current/);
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

test("checking an existing deposit cannot be presented as an unsuccessful new transfer", () => {
  const component = file("../../../frontend/src/components/DepositModal.tsx");
  assert.match(component, /setErrorSource\("check"\)/);
  assert.match(component, /setError\(t\("common\.load_error"\) \+ " \(DIRECT_DEPOSIT_CHECK_UNAVAILABLE\)"\)/);
  assert.match(component, /errorSource === "check" \? t\("common\.data_unavailable"\)/);
  assert.doesNotMatch(component, /setError\(t\("deposit\.direct_open_failed"\) \+ " \(DIRECT_DEPOSIT_CHECK_UNAVAILABLE\)"\)/);
});

test("official wallet confirmation portal stays interactive during EFHC modal background inert", () => {
  const modal = file("../../../frontend/src/components/ui/Modal.tsx");
  assert.match(modal, /child\.id !== "tc-widget-root"/);
  assert.match(modal, /walletRoot\.contains\(document\.activeElement\)/);
  assert.match(modal, /data-tc-actions-modal-container/);
  assert.match(modal, /element\.setAttribute\("inert", ""\)/);
  assert.match(modal, /modalBackgroundInertSnapshots\.delete\(element\)/);
  const provider = file("../../../frontend/src/lib/wallet-provider/WalletProvider.tsx");
  assert.match(provider, /OfficialTonConnectProvider/);
  assert.match(provider, /modals:\s*"all"/);
});

test("all supported languages show a non-empty review and explicit fee caveat", () => {
  const langs = ["en","ru","uk","de","fr","es","it","tr","pl","da","hi","id","sw","pt","ko","ja"];
  const keys = ["title","send","receive","recipient","ton_attached",
    "network_fee","fee_pending","fee_explanation","details","network",
    "sender","execution","master","forward_ton","memo","valid_until",
    "confirm","edit"];
  for (const lang of langs) {
    const dict = JSON.parse(file("../../../frontend/public/locale/" + lang + ".json"));
    for (const suffix of keys) {
      const key = "deposit.review_" + suffix;
      assert.ok(typeof dict[key] === "string" && dict[key].trim().length > 0,
        "missing review locale " + lang + " " + key);
    }
  }
});

test("transfer never connects or prepares: explicit restore and signing are separate", async () => {
  const src = file("../../../frontend/src/components/DepositModal.tsx");
  const from = src.indexOf("async function sendDirectEfhcDeposit()");
  const to = src.indexOf("\n  return (", from);
  const handler = src.slice(from, to);
  const calls = [];
  const make = ({verifiedSessionReady=false, transferReady=false, walletConnectionPending=false,
    preparedDeposit=null, walletSession=null, linkedPrimaryAddress=null, wallets=[]}={}) =>
    new Function("scope", `with(scope){${handler}; return {sendDirectEfhcDeposit,restoreDepositWallet};}`)({
      globalId:"0000016001", amountValid:true, preparedDeposit, preparing:false,
      sendInProgress:{current:false}, walletConnectInProgress:{current:false},
      transferReady, verifiedSessionReady, walletConnectionPending, walletSession, linkedPrimaryAddress, expectedResumeAddress:null,
      walletsMe:{data:{wallets},isError:false},setExpectedResumeAddress:()=>{},
      setErrorSource:()=>{},setError:()=>{},setOpeningWallet:()=>{},t:key=>key,isUserRejected:()=>false,
      props:{onConnectWallet:async()=>{calls.push("connect")},onResumeWallet:async(address)=>{calls.push("resume:"+address)}},
      sendPreparedDirectDeposit:()=>calls.push("send"),
    });
  await make().sendDirectEfhcDeposit();
  await make({verifiedSessionReady:true}).sendDirectEfhcDeposit();
  await make({linkedPrimaryAddress:"primary",wallets:[{is_active:true,proof_verified:true}]}).sendDirectEfhcDeposit();
  assert.deepEqual(calls,[]);
  await make().restoreDepositWallet();
  await make({walletConnectionPending:true}).restoreDepositWallet();
  await make({linkedPrimaryAddress:"primary",wallets:[{is_active:true,proof_verified:true}]}).restoreDepositWallet();
  await make({verifiedSessionReady:true,preparedDeposit:{}}).sendDirectEfhcDeposit();
  assert.deepEqual(calls,["connect","resume:primary"]);
  await make({verifiedSessionReady:true,transferReady:true,preparedDeposit:{}}).sendDirectEfhcDeposit();
  assert.deepEqual(calls,["connect","resume:primary","send"]);
  assert.match(src,/disabled=\{!transferReady\}/);
  assert.match(src,/data-direct-deposit-action="restore-wallet"/);
  assert.match(src,/data-direct-deposit-action="retry-preparation"/);
});


test("header Wallet uses management for linked accounts, not Add wallet", () => {
  const layout = file("../../../frontend/src/components/Layout.tsx");
  const from=layout.indexOf("function openHeaderWallet()");
  const to=layout.indexOf("async function disconnectWalletSession()",from);
  const code=layout.slice(from,to);
  const calls=[];
  const run=(wallets,extra={})=>new Function("scope", `with(scope){${code}; return openHeaderWallet;}`)({
    walletsMe:{data:{wallets},isFetching:false,isError:false,...extra},walletSession:null,
    openProfile:(section)=>calls.push(section),openWalletConnect:()=>calls.push("connect"),
  })();
  run([{is_active:true,proof_verified:true},{is_active:true,proof_verified:true}]);
  run([], {isFetching:true});
  run([]);
  assert.deepEqual(calls,["wallet","wallet","connect"]);
  assert.match(layout,/onOpenWallet=\{openHeaderWallet\}/);
  assert.match(layout,/onResumeWallet=\{resumeDepositWallet\}/);
});

test("OWNER: no pre-payment balance check and no EFHC insufficient-funds notice", async () => {
  const src = file("../../../frontend/src/components/DepositModal.tsx");
  assert.doesNotMatch(src, /assertDirectDepositFunds|direct-deposit-funds|resolveSenderJettonBalance|portal\.browser_shop\.insufficient_funds/);
  const start = src.indexOf('if (diagnostic === "WALLET_INSUFFICIENT_FUNDS"');
  const end = src.indexOf('setError(`${t("wallet.transaction_failed")}', start);
  assert.ok(start >= 0 && end > start);
  const guard = src.slice(start, end);
  for (const diagnostic of ["WALLET_INSUFFICIENT_FUNDS","EFHC_JETTON_INSUFFICIENT_FUNDS","GRAM_INSUFFICIENT_FUNDS"]) {
    const calls = [];
    const handle = new Function("diagnostic","setError",guard + 'return "unhandled";');
    assert.equal(handle(diagnostic,value=>calls.push(value)),undefined);
    assert.deepEqual(calls,[null]);
  }
  assert.equal(new Function("diagnostic","setError",guard+'return "unhandled";')("NETWORK_UNAVAILABLE",()=>assert.fail()),"unhandled");
  assert.match(src,/disabled=\{!transferReady\}/);
  assert.match(src,/void sendTransaction\(ready\.tx\)\.then\(/);
});


test("OWNER: wallet cancellation is one dismissible notice, never a transfer error or automatic resend", () => {
  const src = file("../../../frontend/src/components/DepositModal.tsx");
  const rejection = /if \(isUserRejected\(caught\)\) \{([\s\S]*?)\n      \}/g;
  const send = src.slice(src.indexOf("const sendPreparedDirectDeposit = useCallback("),
    src.indexOf("async function checkDepositOnChain()"));
  const branch = [...send.matchAll(rejection)][0][1];
  const changes = [];
  new Function("setTransactionPhase", "setError", branch)(
    value => changes.push(["phase",value]), value => changes.push(["error",value]));
  assert.deepEqual(changes,[["phase","rejected"],["error",null]]);
  assert.doesNotMatch(branch,/setPreparedDeposit|sendTransaction|setOpenedAt|setWalletOpened/);
  assert.doesNotMatch(src,/setError\(t\("wallet.transaction_rejected"\)\)/);
  assert.match(src,/error && transactionPhase !== "rejected"/);
  const notice = src.slice(src.indexOf('data-tonconnect-transaction="rejected"'),
    src.indexOf('{!walletOpened && !verifiedSessionReady && !error'));
  assert.equal((notice.match(/wallet\.transaction_rejected/g) || []).length,1);
  assert.match(notice,/<button\s+type="button"/);
  assert.match(notice,/aria-label=\{t\("common.close"\)\}/);
  assert.match(notice,/data-direct-deposit-action="dismiss-rejected"\s+onClick=\{\(\) => setTransactionPhase\("idle"\)\}/);
  assert.doesNotMatch(src,/transactionPhase === "error" \|\| transactionPhase === "rejected"/);
  assert.match(src,/disabled=\{!transferReady\}/);
});
