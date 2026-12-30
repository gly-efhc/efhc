import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { compileTestSource, runTestCommonJs } from "../helpers/test-compiler.mjs";

const root = fileURLToPath(new URL("../../../frontend/", import.meta.url));
const helper = resolve(root, "src/lib/wallet-provider/tonConnectRestoreGate.ts");

test("a delayed official restore with an existing HTTP session never authorizes reconnect", async () => {
  assert.ok(existsSync(helper), "wallet restore must distinguish a retained SDK session from no session");
  const { canSettleTonConnectRestore } = runTestCommonJs(compileTestSource(readFileSync(helper, "utf8")), {});
  let connected = false;
  let probes = 0;
  const sdk = { isConnected: () => connected, getSessionId: async () => { probes++; return "synthetic-session"; } };
  assert.equal(await canSettleTonConnectRestore(sdk), false);
  connected = true;
  assert.equal(await canSettleTonConnectRestore(sdk), true);
  assert.equal(probes, 1);
});

test("definite absent SDK session allows explicit connection, an exception does not", async () => {
  assert.ok(existsSync(helper));
  const { canSettleTonConnectRestore } = runTestCommonJs(compileTestSource(readFileSync(helper, "utf8")), {});
  assert.equal(await canSettleTonConnectRestore({ isConnected: () => false, getSessionId: async () => null }), true);
  assert.equal(await canSettleTonConnectRestore({ isConnected: () => false, getSessionId: async () => { throw Error("temporary"); } }), false);
  let connected = false;
  assert.equal(await canSettleTonConnectRestore({ isConnected: () => connected, getSessionId: async () => { connected = true; return null; } }), true);
});

test("the shared provider probes only the official SDK, keeps recovery and never restarts a connection", () => {
  const provider = readFileSync(resolve(root, "src/lib/wallet-provider/WalletProvider.tsx"), "utf8");
  assert.match(provider, /canSettleTonConnectRestore\(/);
  assert.match(provider, /tonConnectUI\.connector\.getSessionId\(\)/);
  assert.doesNotMatch(provider, /restoreSettled = restored \|\| restoreFailed/);
  assert.match(provider, /!target\?\.getSnapshot\(\)\.available \|\| !target\.getSnapshot\(\)\.restoreSettled/);
  assert.match(provider, /const approvedWallet = tonConnectUI\.connector\.wallet/);
  assert.match(provider, /tonConnectUI\.connector\.wallet !== approvedWallet/);
});
