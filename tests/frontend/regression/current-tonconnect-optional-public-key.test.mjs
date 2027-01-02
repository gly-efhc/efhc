import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { compileTestSource, runTestCommonJs } from "../helpers/test-compiler.mjs";

const frontend = new URL("../../../frontend/", import.meta.url);
const dependency = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("package.json", frontend));
const source = (path) => readFileSync(new URL(path, frontend), "utf8");
const chainGuard = runTestCommonJs(
  compileTestSource(source("src/lib/ton/testnet-guard.ts")), {},
);
const { buildTonAccountLoginProof } = runTestCommonJs(
  compileTestSource(source("src/lib/ton-auth.ts")),
  {
    require: (id) => {
      if (id === "zod") return dependency("zod");
      if (id === "./ton/testnet-guard") return chainGuard;
      if (["./api", "./auth-session", "./ton/ton-proof-challenge",
        "./auth-session-client", "./referral-start-param"].includes(id)) return {};
      throw Error("Unexpected import: " + id);
    },
  },
);

test("official SDK missing publicKey does not block fresh login proof", () => {
  const challenge = {
    challenge_id: "11111111-1111-1111-1111-111111111111",
    payload: "A".repeat(43), expires_at: new Date(Date.now() + 60_000).toISOString(),
  };
  const wallet = {
    account: { address: "0:" + "11".repeat(32), chain: "-239", walletStateInit: "synthetic-state-init" },
    connectItems: { tonProof: { proof: { timestamp: 1, domain: { lengthBytes: 3, value: "app" },
      signature: "synthetic-signature", payload: challenge.payload } } },
  };
  const body = buildTonAccountLoginProof(wallet, challenge);
  assert.equal(body.public_key, null);
  assert.equal(body.proof.payload, challenge.payload);
  assert.equal(body.proof.state_init, wallet.account.walletStateInit);
  wallet.account.publicKey = "ff".repeat(32);
  assert.equal(buildTonAccountLoginProof(wallet, challenge).public_key, wallet.account.publicKey);
  assert.equal(buildTonAccountLoginProof(wallet, { ...challenge, payload: "B".repeat(43) }), null);
  assert.equal(buildTonAccountLoginProof(wallet, { ...challenge, expires_at: "1970-01-01T00:00:00Z" }), null);
  wallet.account.chain = "-3";
  assert.throws(() => buildTonAccountLoginProof(wallet, challenge), /TON_MAINNET_WALLET_REQUIRED/);
});
