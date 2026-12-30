import { compileTestSource } from "../helpers/test-compiler.mjs";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { createRequire } from "node:module";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

function loadTs(path, dependencies) {
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const compiled = compileTestSource(source);
  const mod = { exports: {} };
  const dependency = (name) => {
    if (!Object.hasOwn(dependencies, name)) {
      throw new Error("Unmocked runtime dependency: " + name);
    }
    return dependencies[name];
  };
  new Function("module", "exports", "require", compiled)(
    mod, mod.exports, dependency,
  );
  return mod.exports;
}

const request = Object.freeze({
  validUntil: 1_800_000_000,
  network: "-239",
  from: "test-owner",
  messages: [{ address: "test-sender-jetton-wallet", amount: "50000000", payload: "test-boc" }],
});
const wallet = Object.freeze({ account: { address: "test-owner", chain: "-239" } });

function loadSend(networkGuard = (requested, connected) => {
  if (requested !== "-239" || connected !== "-239") {
    throw new Error("TON_MAINNET_TRANSACTION_REQUIRED");
  }
}) {
  return loadTs("../../../frontend/src/lib/tonconnect.ts", {
    "./ton/ton-proof-challenge": {},
    "./ton/testnet-guard": {
      requireGenesisTransactionNetwork: networkGuard,
      requireGenesisWalletNetwork: () => undefined,
    },
    "../services/tonConnect.service": {},
  });
}

test("official sendTransaction is invoked synchronously in the click stack, before wallet response", async () => {
  const { sendTonConnectTransaction } = loadSend();
  const calls = [];
  let respond;
  const pendingWalletResponse = new Promise((resolve) => { respond = resolve; });
  const ui = {
    sendTransaction(value) {
      calls.push(value);
      return pendingWalletResponse;
    },
  };
  const result = sendTonConnectTransaction(ui, request, wallet);
  assert.deepEqual(calls, [request], "SDK call must not await any RPC or microtask");
  respond({ boc: "base64-signed-boc" });
  assert.deepEqual(await result, {
    boc: "base64-signed-boc",
    traceId: null,
  });
});

test("mismatched wallet network fails closed before any SDK send", async () => {
  const { sendTonConnectTransaction } = loadSend();
  let sendCalls = 0;
  const ui = { sendTransaction() { sendCalls++; return Promise.resolve({ boc: "invalid" }); } };
  const result = sendTonConnectTransaction(ui, request, {
    account: { chain: "-3" },
  });
  assert.equal(sendCalls, 0);
  await assert.rejects(result, /TON_MAINNET_TRANSACTION_REQUIRED/);
});

test("wallet rejection stays distinguishable from an unsigned response", async () => {
  const { sendTonConnectTransaction, TonConnectUserRejectedError } = loadSend();
  const ui = {
    sendTransaction() {
      return Promise.reject(Object.assign(new Error("User rejected"), {
        name: "UserRejectsError",
      }));
    },
  };
  await assert.rejects(
    sendTonConnectTransaction(ui, request, wallet),
    TonConnectUserRejectedError,
  );
});

test("wallet opening alone and a fulfilled result without signed BOC are not success", async () => {
  const { sendTonConnectTransaction } = loadSend();
  for (const value of [undefined, {}, { boc: "" }, { boc: null }]) {
    const ui = { sendTransaction: () => Promise.resolve(value) };
    await assert.rejects(
      sendTonConnectTransaction(ui, request, wallet),
      /TONCONNECT_TRANSACTION_RESPONSE_INVALID/,
    );
  }
});

test("official adapter forwards the same transaction synchronously and never substitutes a fake signer", async () => {
  const { sendTonConnectTransaction, isTonConnectUserRejected, TonConnectUserRejectedError } =
    loadSend();
  const { createTonConnectAdapter } = loadTs(
    "../../../frontend/src/lib/wallet-provider/adapters/TonConnectAdapter.ts",
    {
      "../../tonconnect": {
        sendTonConnectTransaction,
        isTonConnectUserRejected,
        TonConnectUserRejectedError,
      },
      "../../ton/testnet-guard": {
        GENESIS_WALLET_CHAIN: "-239",
        isGenesisTestRuntime: () => false,
        requireGenesisWalletNetwork: () => undefined,
      },
      "../types": {
        WalletAdapterUnavailableError: class extends Error {},
        WalletUserRejectedError: class extends Error {},
      },
    },
  );
  const calls = [];
  const api = { sendTransaction(value) {
    calls.push(value);
    return Promise.resolve({ boc: "signed-result", traceId: "trace" });
  } };
  const adapter = createTonConnectAdapter({
    tonConnectUI: api,
    wallet,
    address: "test-owner",
    restoreSettled: true,
    modalOpened: false,
  });
  const promise = adapter.sendTransaction(request);
  assert.deepEqual(calls, [request], "adapter must not defer the official SDK action");
  assert.deepEqual(await promise, {
    boc: "signed-result",
    traceId: "trace",
    provider: "tonconnect",
  });
});

test("deposit button uses the ready payload without pre-send await and no unattended retry", () => {
  const component = readFileSync(
    new URL("../../../frontend/src/components/DepositModal.tsx", import.meta.url),
    "utf8",
  );
  const from = component.indexOf("const sendPreparedDirectDeposit = useCallback(");
  const to = component.indexOf("async function sendDirectEfhcDeposit()", from);
  assert.ok(from >= 0 && to > from);
  const handler = component.slice(from, to);
  assert.match(handler, /void sendTransaction\(ready\.tx\)\.then\(/);
  assert.doesNotMatch(handler, /await\s+(?:openDeposit|buildEfhcDirectDepositTx|sendTransaction)/);
  assert.match(handler, /if \(sendInProgress\.current\) return;/);
  assert.match(handler, /validUntil <= Math\.floor\(Date\.now\(\) \/ 1000\) \+ 30/);
  assert.match(handler, /setTransactionPhase\("signing"\)/);
  assert.match(handler, /setTransactionPhase\("signed"\)/);
});

test("Official SDK nested wallet error is classified without leaking its raw message", async () => {
  const { sendTonConnectTransaction, TonConnectUserRejectedError } = loadSend();
  const cases = [
    [{name:"BadRequestError",walletError:{code:1,message:"insufficient funds"}},/WALLET_INSUFFICIENT_FUNDS/],
    [{name:"BadRequestError",walletError:{code:1,message:"private wallet detail"}},/TONCONNECT_BAD_REQUEST/],
    [{walletError:{code:100,message:"session detail"}},/TONCONNECT_SESSION_UNAVAILABLE/],
    [{walletError:{code:400,message:"private detail"}},/TONCONNECT_METHOD_UNSUPPORTED/],
    [{name:"WalletTransportError",message:"private bridge URL"},/TONCONNECT_OUTCOME_UNKNOWN/],
    [{walletError:{code:0,message:"unknown broadcast result"}},/TONCONNECT_OUTCOME_UNKNOWN/],
    [{walletError:{code:300,message:"declined"}},TonConnectUserRejectedError],
  ];
  for (const [error, expected] of cases) {
    let count = 0;
    const ui = { sendTransaction() { count++; return Promise.reject(error); } };
    await assert.rejects(sendTonConnectTransaction(ui, request, wallet), expected);
    assert.equal(count,1,"never submit a second wallet request");
  }
});

test("ambiguous response is not declared a failed transfer and cannot offer immediate resend", () => {
  const component = readFileSync(new URL("../../../frontend/src/components/DepositModal.tsx", import.meta.url),"utf8");
  assert.match(component,/TONCONNECT_OUTCOME_UNKNOWN/);
  assert.match(component,/setManualStatusRequested\(true\);\s*setTransactionPhase\("error"\);/);
  assert.match(component,/!walletOpened && !manualStatusRequested\);/);
  assert.match(component,/walletOpened \|\| manualStatusRequested/);
  assert.doesNotMatch(component,/retry-preparation|restore-wallet/);
  assert.doesNotMatch(component,/TONCONNECT_SEND_FAILED/);
});


test("real EFHC payload builders preserve the verified sender and reserved operator", async () => {
  const require = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES
    || new URL("../../../frontend/package.json", import.meta.url));
  const { Address, Cell } = require("@ton/core");
  const user = "0:" + "1".repeat(64);
  const operator = "0:" + "2".repeat(64);
  const recipient = "0:" + "3".repeat(64);
  const jetton = "0:" + "4".repeat(64);
  const lookedUp = [];
  // Real builders and TON cell encoder, synthetic read-only RPC fixture.
  const runtime = sourceRuntime({overrides:{
    "@ton/ton": {
      TonClient: class {
        async runMethod(master, method, [owner]) {
          assert.equal(method, "get_wallet_address");
          lookedUp.push(owner.cell.beginParse().loadAddress().toRawString());
          return {stack:{readAddress:()=>Address.parse(jetton)}};
        }
      },
    },
  }});
  const { EFHC_JETTON_MASTER_ADDRESS: master } = runtime.load("lib/ton/constants.ts");
  const { buildEfhcDirectDepositTx } = runtime.load("lib/ton/efhc-deposit-transfer.ts");
  const { buildEfhcWithdrawTonConnectTx, buildEfhcWithdrawStructuredJettonTx,
    bindEfhcWithdrawPayoutIntent } = runtime.load("lib/ton/efhc-withdraw-transfer.ts");
  const {GENESIS_JSON_RPC_ENDPOINT: endpoint} = runtime.load("lib/ton/testnet-guard.ts");
  const direct=await buildEfhcDirectDepositTx({
    endpoint, senderOwnerAddress:user, receiverOwnerAddress:recipient,
    jettonMasterAddress:master, amountEfhc:"1", payloadText:"EFHC:GID:0000000001",
    feeMessageTonAmount:"50000000", forwardTonAmount:"1",
  });
  assert.equal(Address.parse(direct.from).toRawString(),user);
  assert.equal(Address.parse(direct.messages[0].address).toRawString(),jetton);
  const directBody=Cell.fromBase64(direct.messages[0].payload).beginParse();
  assert.equal(directBody.loadUint(32),0x0f8a7ea5);
  assert.equal(directBody.loadUintBig(64),0n);
  assert.equal(directBody.loadCoins(),100000000n);
  assert.equal(directBody.loadAddress().toRawString(),recipient);
  assert.equal(directBody.loadAddress().toRawString(),user);

  const prepared = {senderOwnerAddress:operator, recipientOwnerAddress:recipient,
    amountEfhc:"10", feeMessageTonAmount:"50000000"};
  const reservation = {queryId:"77", validUntil:Math.floor(Date.now()/1000)+600,
    sender:operator, recipient, amountEfhc:"10"};
  const raw=bindEfhcWithdrawPayoutIntent(
    await buildEfhcWithdrawTonConnectTx({endpoint,...prepared}), reservation,
  );
  assert.equal(raw.from,operator);
  assert.notEqual(raw.from,recipient);
  assert.equal(Address.parse(raw.messages[0].address).toRawString(),jetton);
  const payoutBody=Cell.fromBase64(raw.messages[0].payload).beginParse();
  assert.equal(payoutBody.loadUint(32),0x0f8a7ea5);
  assert.equal(payoutBody.loadUintBig(64),77n);
  assert.equal(payoutBody.loadCoins(),1000000000n);
  assert.equal(payoutBody.loadAddress().toRawString(),recipient);
  assert.equal(payoutBody.loadAddress().toRawString(),operator);
  const structured=bindEfhcWithdrawPayoutIntent(
    buildEfhcWithdrawStructuredJettonTx(prepared), reservation,
  );
  assert.equal(structured.from,operator);
  assert.equal(Address.parse(structured.items[0].destination).toRawString(),recipient);
  assert.equal(Address.parse(structured.items[0].responseDestination).toRawString(),operator);
  assert.equal(structured.items[0].queryId,"77");
  assert.deepEqual(lookedUp,[user,operator]);
});
