import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";
import { createRequire } from "node:module";
import { Address } from "@ton/core";

const source = readFileSync(
  new URL("../../../frontend/src/lib/ton/testnet-guard.ts", import.meta.url),
  "utf8",
);

function loadGuard(walletNetwork, dataSource = "demo_backend") {
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const mod = { exports: {} };
  const fakeProcess = { env: {
    NEXT_PUBLIC_EFHC_DATA_SOURCE: dataSource,
    NEXT_PUBLIC_EFHC_WALLET_NETWORK: walletNetwork,
  } };
  new Function("module", "exports", "process", compiled)(mod, mod.exports, fakeProcess);
  return mod.exports;
}

test("all environments select Mainnet for every default or stale TEST data source", () => {
  for (const dataSource of [undefined, "production", "demo_backend"]) {
    const guard = loadGuard(undefined, dataSource);
    assert.equal(guard.GENESIS_WALLET_CHAIN, "-239");
    guard.requireGenesisWalletNetwork("-239");
    guard.requireGenesisTransactionNetwork("-239", "-239");
    guard.requireGenesisJsonRpcEndpoint(guard.TON_MAINNET_JSON_RPC_ENDPOINT);
    assert.throws(() => guard.requireGenesisWalletNetwork("-3"));
    assert.throws(() => guard.requireGenesisTransactionNetwork("-3", "-239"));
    assert.throws(() => guard.requireGenesisTransactionNetwork("-239", "-3"));
    assert.throws(() => guard.requireGenesisJsonRpcEndpoint(guard.TON_TESTNET_JSON_RPC_ENDPOINT));
  }
});

test("VPS production uses mainnet even without a build override and rejects testnet", () => {
  for (const override of [undefined, "testnet", "mainnet"]) {
    const guard = loadGuard(override, "production");
    assert.equal(guard.GENESIS_WALLET_CHAIN, "-239");
    guard.requireGenesisTransactionNetwork("-239", "-239");
    guard.requireGenesisJsonRpcEndpoint(guard.TON_MAINNET_JSON_RPC_ENDPOINT);
    assert.throws(() => guard.requireGenesisWalletNetwork("-3"));
    assert.throws(() => guard.requireGenesisTransactionNetwork(undefined, "-239"));
    assert.throws(() => guard.requireGenesisTransactionNetwork("-3", "-239"));
    assert.throws(() => guard.requireGenesisJsonRpcEndpoint(guard.TON_TESTNET_JSON_RPC_ENDPOINT));
  }
});

test("OWNER mainnet wallet signing and RPC require exact mainnet chain", () => {
  const guard = loadGuard("mainnet");
  assert.equal(guard.GENESIS_WALLET_CHAIN, "-239");
  guard.requireGenesisWalletNetwork("-239");
  guard.requireGenesisTransactionNetwork("-239", "-239");
  guard.requireGenesisJsonRpcEndpoint(guard.TON_MAINNET_JSON_RPC_ENDPOINT);
  assert.throws(() => guard.requireGenesisWalletNetwork("-3"));
  assert.throws(() => guard.requireGenesisWalletNetwork(undefined));
  assert.throws(() => guard.requireGenesisTransactionNetwork("-3", "-239"));
  assert.throws(() => guard.requireGenesisTransactionNetwork("-239", "-3"));
  assert.throws(() => guard.requireGenesisJsonRpcEndpoint(guard.TON_TESTNET_JSON_RPC_ENDPOINT));
  assert.throws(() => guard.requireGenesisJsonRpcEndpoint("https://toncenter.com.evil.example/api/v" + "2/jsonRPC"));
});

test("invalid or Testnet override cannot select a Testnet wallet", () => {
  for (const override of ["random-mainnet-like", "testnet", "-3", ""]) {
    const guard = loadGuard(override);
    assert.equal(guard.GENESIS_WALLET_CHAIN, "-239");
    assert.throws(() => guard.requireGenesisWalletNetwork("-3"));
    assert.throws(() => guard.requireGenesisTransactionNetwork("-3", "-239"));
    assert.throws(() => guard.requireGenesisJsonRpcEndpoint(guard.TON_TESTNET_JSON_RPC_ENDPOINT));
  }
});

test("official adapter uses one selected chain without a second wallet protocol", () => {
  const code = readFileSync(
    new URL("../../../frontend/src/lib/wallet-provider/adapters/TonConnectAdapter.ts", import.meta.url),
    "utf8",
  );
  assert.match(code, /ui\.setConnectionNetwork\(GENESIS_WALLET_CHAIN\)/);
  assert.match(code, /requireGenesisWalletNetwork\(args\.wallet\.account\.chain\)/);
  assert.match(code, /await ui\.openModal\(\)/);
  assert.doesNotMatch(code, /new TonConnect\(/);
});

test("mainnet Pages deployment is explicit rather than inferred from a wallet address", () => {
  const yaml = readFileSync(
    new URL("../../../.github/workflows/efhc-pages.yml", import.meta.url),
    "utf8",
  );
  assert.match(yaml, /NEXT_PUBLIC_EFHC_WALLET_NETWORK: 'mainnet'/);
  assert.match(yaml, /NEXT_PUBLIC_EFHC_DATA_SOURCE: 'demo_backend'/);
});

test("disconnect requires SDK success and clears the previous one-time proof", () => {
  const layout = readFileSync(
    new URL("../../../frontend/src/components/Layout.tsx", import.meta.url),
    "utf8",
  );
  const fn = layout.split("async function disconnectWalletSession() {")[1]
    ?.split("\n  function openDeposit()")[0];
  assert.ok(fn, "EFHC disconnect handler must exist");
  assert.match(fn, /try\s*\{\s*await disconnectWallet\(\)/);
  assert.match(fn, /catch\s*\{/);
  assert.match(fn, /setConnectionPhase\("error"\)/);
  assert.match(fn, /setProofState\(null\)/);
  assert.match(fn, /bindingAttemptRef\.current = ""/);
  assert.match(fn, /setConnectionPhase\("disconnected"\)/);
  assert.doesNotMatch(fn, /disconnectWallet\(\)\.catch/);
});


test("Jetton send uses the exact wallet network, independent of Genesis TEST data source", () => {
  const builderSource = readFileSync(
    new URL("../../../frontend/src/lib/ton/jetton-transfer-builder.ts", import.meta.url),
    "utf8",
  );
  // Mainnet Pages intentionally retains demo_backend for its internal economy:
  // that data source must never force a real wallet transaction onto testnet.
  assert.match(builderSource, /network:\s*GENESIS_WALLET_CHAIN/);
  assert.doesNotMatch(builderSource, /network:\s*isGenesisTestRuntime\(\)/);

  const compiled = ts.transpileModule(builderSource, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const cell = () => ({
    storeUint() { return this; },
    storeStringTail() { return this; },
    storeCoins() { return this; },
    storeAddress() { return this; },
    storeBit() { return this; },
    storeRef() { return this; },
    endCell() { return { toBoc: () => Buffer.from("jetton-transfer-test") }; },
  });
  const transactionPlan = {
    amountUnits: 100000000n,
    queryId: 0n,
    payloadText: "EFHC:GID:0000003101",
    recipient: { strategy: "owner_derived_wallet", address: "recipient" },
    responseDestination: "sender",
    forwardTonAmount: "0",
    feeMessageTonAmount: "50000000",
  };
  for (const [walletNetwork, expectedNetwork] of [
    [undefined, "-239"],
    ["mainnet", "-239"],
    ["testnet", "-239"],
  ]) {
    const networkPolicy = loadGuard(walletNetwork, "demo_backend");
    const fakeRequire = (name) => {
      if (name === "./testnet-guard") return networkPolicy;
      if (name === "@ton/core") return { beginCell: cell, Address: { parse: (x) => x } };
      if (name === "@ton/ton") return {};
      throw new Error(`Unexpected dependency: ${name}`);
    };
    const mod = { exports: {} };
    new Function("module", "exports", "require", compiled)(mod, mod.exports, fakeRequire);
    const tx = mod.exports.buildJettonTransferTonConnectTx(transactionPlan, "sender-jetton-wallet");
    assert.equal(tx.network, expectedNetwork);
    assert.equal(tx.messages.length, 1);
    assert.equal(tx.messages[0].amount, "50000000");
    assert.ok(tx.messages[0].payload);
    networkPolicy.requireGenesisTransactionNetwork(tx.network, expectedNetwork);
  }
});


test("direct EFHC deposit reads transfer metadata without monetary POST", () => {
  const source = readFileSync(
    new URL("../../../frontend/src/services/directDeposit.service.ts", import.meta.url),
    "utf8",
  );
  assert.match(source, /apiRequest<unknown>\("\/deposit\/direct-open", "GET"\)/);
  assert.doesNotMatch(source, /apiRequest<unknown>\("\/deposit\/direct-open", "POST"\)/);
});


test("wire normalization rejects Testnet chain and test-only destination before signing", () => {
  const normalizeSource = readFileSync(new URL("../../../frontend/src/lib/ton/tonconnect-normalize.ts", import.meta.url), "utf8");
  const compiled = ts.transpileModule(normalizeSource, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const mod = { exports: {} };
  new Function("module", "exports", "require", compiled)(mod, mod.exports, createRequire(import.meta.url));
  const account = Address.parseRaw("0:" + "ab".repeat(32));
  const destination = account.toString({ bounceable:true, urlSafe:true, testOnly:false });
  const rejected = account.toString({ bounceable:true, urlSafe:true, testOnly:true });
  const tx = { validUntil: 1800000000, network: "-239", messages: [{ address: destination, amount: "1" }] };
  assert.equal(mod.exports.normalizeTonConnectTx(tx).network, "-239");
  assert.equal(mod.exports.normalizeTonConnectTx({...tx, network:"-3"}), null);
  assert.equal(mod.exports.normalizeTonConnectTx({...tx, messages:[{address:rejected,amount:"1"}]}), null);
});
