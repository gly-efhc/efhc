import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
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
  assert.match(component, /disabled=\{transactionPhase === "signing" \|\| manualStatusRequested \|\| walletOpened\}/);
  assert.doesNotMatch(component, /data-direct-deposit-review-(?:attached|fee|recipient)=/);
  assert.match(component, /wallet\.proof_verified === true/);
  assert.match(component, /sameTonAddress\(walletAddress, wallet\.wallet_address\)/);
  assert.match(component, /disabled=\{!transferReady\}/);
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

test("only two dialog actions; transfer never connects or prepares", async () => {
  const src = file("../../../frontend/src/components/DepositModal.tsx");
  const from = src.indexOf("async function sendDirectEfhcDeposit()");
  const to = src.indexOf("\n  return (", from);
  const handler = src.slice(from, to);
  const calls = [];
  const run = (transferReady, preparedDeposit, busy=false) =>
    new Function("scope", `with(scope){${handler}; return sendDirectEfhcDeposit;}`)({
      transferReady, preparedDeposit, sendInProgress:{current:busy},
      sendPreparedDirectDeposit:()=>calls.push("send"),
    })();
  await run(false, {});
  await run(true, null);
  await run(true, {}, true);
  await run(true, {});
  assert.deepEqual(calls,["send"]);
  assert.deepEqual([...src.matchAll(/data-direct-deposit-action="([^"]+)"/g)].map(m=>m[1]),["send-efhc-jetton","cancel"]);
  assert.doesNotMatch(src,/restoreDepositWallet|onConnectWallet|onResumeWallet|retry-preparation|restore-wallet/);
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
  assert.doesNotMatch(layout,/onResumeWallet=\{resumeDepositWallet\}|resumeDepositWallet/);
});

test("OWNER: no pre-payment balance check, no custom notices, and no automatic sends", () => {
  const src = file("../../../frontend/src/components/DepositModal.tsx");
  assert.doesNotMatch(src,/assertDirectDepositFunds|direct-deposit-funds|resolveSenderJettonBalance|noticeKey|showNotice|dismissedNotice|efhc-direct-deposit_notice-text|efhc-tonconnect-dismiss/);
  assert.match(src,/preparationFailures >= 3/);
  assert.match(src,/\[400, 2000, 5000\]\[preparationFailures\]/);
  assert.match(src,/if \(isUserRejected\(caught\)\) \{[\s\S]*?setTransactionPhase\("idle"\);\s*return;/);
  assert.match(src,/setManualStatusRequested\(true\);\s*setTransactionPhase\("error"\)/);
  assert.match(src,/!walletOpened && !manualStatusRequested/);
  assert.match(src,/void sendTransaction\(ready\.tx\)\.then\(/);
  assert.equal((src.match(/sendTransaction\(ready\.tx\)/g)||[]).length,1);
  const css = file("../../../frontend/src/styles/globals.css");
  assert.doesNotMatch(css,/\.efhc-user-direct-deposit-portal \.efhc-tonconnect-transaction > \.efhc-(?:direct-deposit_notice-text|tonconnect-dismiss)/);
});

test("OWNER: retired direct deposit notice keys are absent across all locales and runtime source", () => {
  const retiredKeys = ["deposit.status_checking_title", "deposit.direct_open_failed"];
  const retiredSuffix = /\b(?:status_checking_title|direct_open_failed)\b/;
  const languages = ["en", "ru", "uk", "de", "fr", "es", "it", "tr", "pl", "da", "hi", "id", "sw", "pt", "ko", "ja"];
  for (const lang of languages) {
    const dict = JSON.parse(file("../../../frontend/public/locale/" + lang + ".json"));
    for (const key of retiredKeys) assert.equal(Object.hasOwn(dict, key), false, lang + ": " + key);
  }
  const scan = (dir, includeJson) => {
    for (const item of readdirSync(dir, { withFileTypes: true })) {
      const path = join(dir, item.name);
      if (item.isDirectory()) scan(path, includeJson);
      else if (/\.(?:[cm]?[jt]sx?|html|css)$/.test(item.name) || (includeJson && item.name.endsWith(".json"))) {
        assert.doesNotMatch(readFileSync(path, "utf8"), retiredSuffix, path);
      }
    }
  };
  scan(fileURLToPath(new URL("../../../frontend/src/", import.meta.url)), true);
  scan(fileURLToPath(new URL("../../../frontend/public/", import.meta.url)), false);
});

test("historical locale keys remain intact for shared compatibility", () => {
  const expected = {
  "en": [
    "Transfer unavailable",
    "Loading error"
  ],
  "ru": [
    "Перевод недоступен",
    "Ошибка загрузки"
  ],
  "uk": [
    "Переказ недоступний",
    "Помилка завантаження"
  ],
  "de": [
    "Überweisung nicht verfügbar",
    "Ladefehler"
  ],
  "fr": [
    "Transfert indisponible",
    "Erreur de chargement"
  ],
  "es": [
    "Transferencia no disponible",
    "Error de carga"
  ],
  "it": [
    "Trasferimento non disponibile",
    "Errore di caricamento"
  ],
  "tr": [
    "Transfer kullanılamıyor",
    "Yükleme hatası"
  ],
  "pl": [
    "Przelew niedostępny",
    "Błąd wczytywania"
  ],
  "da": [
    "Overførsel utilgængelig",
    "Indlæsningsfejl"
  ],
  "hi": [
    "ट्रांसफ़र उपलब्ध नहीं है",
    "लोड करने में त्रुटि"
  ],
  "id": [
    "Transfer tidak tersedia",
    "Gagal memuat"
  ],
  "sw": [
    "Uhamisho haupatikani",
    "Hitilafu ya kupakia"
  ],
  "pt": [
    "Transferência indisponível",
    "Erro de carregamento"
  ],
  "ko": [
    "전송할 수 없습니다",
    "로딩 오류"
  ],
  "ja": [
    "送金できません",
    "読み込みエラー"
  ]
};
  for(const [lang,[prep,load]] of Object.entries(expected)){
    const dict=JSON.parse(file("../../../frontend/public/locale/"+lang+".json"));
    assert.equal(dict["deposit.direct_notice_preparation_unavailable"],prep,lang);
    assert.equal(dict["deposit.direct_notice_load_failed"],load,lang);
  }
});

test("official cancellation re-arms only unsigned preparation; unknown outcome locks resend; success signals Watcher once", async () => {
  const src = file("../../../frontend/src/components/DepositModal.tsx");
  const start = src.indexOf("const sendPreparedDirectDeposit = useCallback(");
  const end = src.indexOf("async function sendDirectEfhcDeposit()", start);
  const code = ts.transpileModule(src.slice(start,end), {compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;
  const exercise = async (outcome) => {
    const calls = [], state = {}, busy = {current:false};
    const ready = {senderAddress:"owner", ownerGlobalId:"0000001001", amount:"100", tx:{validUntil:Math.floor(Date.now()/1000)+600}};
    const handler = new Function("scope", `with(scope){${code}; return sendPreparedDirectDeposit;}`)({
      useCallback:fn=>fn, verifiedSessionReady:true, sameTonAddress:(a,b)=>a===b,
      globalId:"0000001001", walletAddress:"owner", amount:"100", creditAmount:"100",
      sendInProgress:busy, isUserRejected:error=>error.message==="rejected",
      directDepositFailureCode:error=>error.message,
      setPreparedDeposit:value=>{state.prepared=value}, setTransactionPhase:value=>{state.phase=value},
      setPreparationFailures:value=>{state.failures=value}, setWalletOpened:value=>{state.opened=value},
      setManualStatusRequested:value=>{state.unknown=value},
      sendTransaction:()=>{calls.push("send");return outcome==="signed"?Promise.resolve({boc:"signed"}):Promise.reject(new Error(outcome));},
      notifyDirectDepositSubmitted:()=>{calls.push("watcher");return Promise.resolve()},
    });
    handler(ready); handler(ready);
    await new Promise(resolve=>setImmediate(resolve));
    return {calls,state,busy:busy.current};
  };
  const cancelled=await exercise("rejected");
  assert.deepEqual(cancelled.calls,["send"]);
  assert.equal(cancelled.state.phase,"idle");
  assert.equal(cancelled.state.prepared,null);
  assert.equal(cancelled.state.failures,0);
  assert.equal(cancelled.busy,false);
  const ambiguous=await exercise("TONCONNECT_OUTCOME_UNKNOWN");
  assert.deepEqual(ambiguous.calls,["send"]);
  assert.equal(ambiguous.state.phase,"error");
  assert.equal(ambiguous.state.unknown,true);
  const signed=await exercise("signed");
  assert.deepEqual(signed.calls,["send","watcher"]);
  assert.equal(signed.state.opened,true);
  assert.equal(signed.state.phase,"signed");
});
