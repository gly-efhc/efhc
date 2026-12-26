import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const read = p => readFileSync(new URL("../../../frontend/src/" + p, import.meta.url), "utf8");
function loadIntent() {
  const seen = [];
  const cell = {
    storeUint(value, bits) { seen.push([value, bits]); return cell; },
    storeCoins(value) { seen.push([value, "coins"]); return cell; },
    storeAddress() { return cell; },
    storeBit() { return cell; },
    endCell() { return { toBoc: () => Buffer.from("mock-bound-payload") }; },
  };
  const deps = {
    "@ton/core": { Address: { parse: value => ({ equals: other => other.value === value, value }) }, beginCell: () => cell },
    "./jetton-transfer-builder": {},
    "./constants": { EFHC_JETTON_DECIMALS: 8, EFHC_JETTON_MASTER_ADDRESS: "master" },
    "./units": { parseEfhcJettonD8: value => BigInt(value.replace(".", "")) },
  };
  const source = ts.transpileModule(read("lib/ton/efhc-withdraw-transfer.ts"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const mod = { exports: {} };
  new Function("module", "exports", "require", source)(mod, mod.exports, name => deps[name]);
  return { bind: mod.exports.bindEfhcWithdrawPayoutIntent, seen };
}

test("one server uint64 nonce and deadline bind raw and structured TON transfers", () => {
  const { bind, seen } = loadIntent();
  const validUntil = Math.floor(Date.now() / 1000) + 600;
  const args = { queryId: "18446744073709551615", validUntil, sender: "s", recipient: "r", amountEfhc: "10.00000000" };
  const raw = bind({ validUntil: 0, network: "-239", messages: [{ address: "jetton-wallet", amount: "50000000", payload: "old" }] }, args);
  assert.equal(raw.validUntil, validUntil);
  assert.equal(raw.from, "s");
  assert.equal(raw.messages[0].amount, "50000000");
  assert.deepEqual(seen.slice(0, 3), [[0x0f8a7ea5, 32], [18446744073709551615n, 64], [1000000000n, "coins"]]);
  const structured = bind({ validUntil: 0, network: "-239", items: [{ type: "jetton", master: "master", destination: "r", amount: "1000000000" }] }, args);
  assert.equal(structured.validUntil, validUntil);
  assert.equal(structured.items[0].queryId, args.queryId);
  assert.equal(structured.items[0].amount, "1000000000");
  for (const bad of ["0", "18446744073709551616", "x"]) assert.throws(() => bind(raw, {...args, queryId: bad}));
  assert.throws(() => bind(raw, {...args, recipient: "s"}));
  assert.throws(() => bind(raw, {...args, validUntil: 1}));
});

test("UI never independently finalizes or repeats payout, only binds evidence", () => {
  const page = read("pages/admin/withdrawals.tsx");
  assert.doesNotMatch(page, /MARK_PAID_PATH|APPROVE_PATH|Проверить оплату|Подтвердить оплату вручную|Проверить консистентность/);
  assert.match(page, /sendTransaction\(boundTx\)/);
  assert.match(page, /await submitPayoutEvidence\(item, local\)/);
  assert.match(page, /payout_pending_confirmation/);
  assert.match(page, /Ожидает подтверждения/);
  assert.match(page, /router\.push\("\/admin\/withdrawals\/analytics"\)/);
  assert.doesNotMatch(page, /AdminWithdrawalsDashboardRuntime|statuses\.map\(async \(nextStatus\)/);
  assert.match(page, /downloadNativeAdminLog\(/);
  assert.match(page, /readOnly value=\{selected\.external_address/);
});
