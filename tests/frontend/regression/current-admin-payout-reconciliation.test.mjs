import { loadTestModule } from "../helpers/test-compiler.mjs";
import { compileTestSource } from "../helpers/test-compiler.mjs";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
const { createWithdrawQueueReadGate } = loadTestModule(new URL("../../../frontend/src/lib/withdrawQueueReadGate.ts", import.meta.url));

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
  const source = compileTestSource(read("lib/ton/efhc-withdraw-transfer.ts"));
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
  assert.match(page, /readOnly value=\{publicRecipientAddress\(selected\.external_address/);
  assert.match(page, /recipientOwnerAddress: item\.external_address/);
  assert.match(page, /recipient: reservation\.recipient_external_address!/);
  assert.match(page, /reason: WITHDRAW_REJECTION_COMMENT/);
  assert.match(page, /key: "reason",[\s\S]*?readOnly: true/);
  assert.doesNotMatch(page, /setConfirmForm|confirmForm/);
});

test("four payout statuses share one compact row, with All retaining the unfiltered list", () => {
  const page = read("pages/admin/withdrawals.tsx");
  const panel = read("components/admin/AdminWithdrawalsMobileDecisionPanel.tsx");
  const fit = read("components/admin/fitAdminLabel.ts");
  const css = read("styles/admin-withdrawals.module.css");
  const options = panel.slice(panel.indexOf("const STATUS_OPTIONS"), panel.indexOf("] as const"));
  assert.deepEqual([...options.matchAll(/\["([^"]*)",\s*"([^"]*)"\]/g)].map(match => match[1]),
    ["", "PENDING", "PAID", "REJECTED"]);
  assert.doesNotMatch(panel, /filtersOpen|Только VIP|aria-label="Фильтры"|repairConsistency/);
  assert.doesNotMatch(page, /vip_only|repairConsistency|refreshSelectedCase/);
  assert.match(page, /if \(status\) q\.set\("status", status\)/);
  assert.match(panel, /data-admin-status-filter-layout="segmented-four"/);
  assert.match(panel, /data-admin-withdraw-status-label="true" ref=\{fitAdminLabel\}/);
  assert.match(fit, /ADM-03"\] \[data-admin-withdraw-status-label="true"\]/);
  assert.match(css, /grid-template-columns:\s*repeat\(4, minmax\(0, 1fr\)\)/);
  assert.match(css, /white-space:\s*nowrap/);
  assert.match(css, /align-items:\s*center\s*!important/);
  assert.match(css, /background:\s*var\(--efhc-admin-active-plane,/);
  assert.match(css, /border:\s*1px solid var\(--efhc-admin-canon-border\)/);
});

test("a new withdrawal filter supersedes old list reads and pagination", () => {
  const gate = createWithdrawQueueReadGate();
  const waiting = gate.begin();
  const paging = gate.beginPage();
  assert.equal(paging, waiting);
  assert.equal(gate.beginPage(), null);
  const paid = gate.begin();
  assert.equal(gate.isCurrent(waiting), false);
  assert.equal(gate.isCurrentPage(paging), false);
  assert.equal(gate.isCurrent(paid), true);
  const paidPage = gate.beginPage();
  gate.finishPage(paging); // stale finally cannot clear the current pagination
  assert.equal(gate.isCurrentPage(paidPage), true);
  gate.finishPage(paidPage);
  assert.notEqual(gate.beginPage(), null);

  const page = read("pages/admin/withdrawals.tsx");
  assert.match(page, /loadedScope\.query === query/);
  assert.match(page, /scopeReady \? items : \[\]/);
  assert.match(page, /if \(!isCurrent\(\)\) return;\s*const rows = assertWithdrawalScope/);
  assert.match(page, /if \(!isCurrent\(\)\) return;\s*const page = assertWithdrawalScope/);
  assert.match(page, /admin_withdrawals_status_scope_violation/);
});

test("Only a precise TonConnect refusal reports rejection; unknown results remain protected", () => {
  const page = read("pages/admin/withdrawals.tsx");
  const send = page.slice(page.indexOf("async function executeWalletPayout"), page.indexOf("async function payWithWallet"));
  const rejection = page.slice(page.indexOf("async function submitPayoutRejection"), page.indexOf("async function executeWalletPayout"));
  assert.match(send, /error instanceof WalletUserRejectedError && error\.explicitRpcRejection/);
  assert.match(send, /error\.adapterId === "tonconnect" && getAuthAuthorizationHeader\(\) === authorization/);
  assert.match(send, /await submitPayoutRejection\(item, reservation\);\s*return;/);
  assert.match(send, /throw error;/);
  assert.match(rejection, /wallet_outcome: "user_rejected"/);
  assert.match(rejection, /wallet_rejection_code: 300/);
  assert.match(rejection, /idempotencyKey: reservation\.idempotency_key!/);
  assert.match(rejection, /value\.reserved !== false[\s\S]*?value\.safe_to_send !== false[\s\S]*?value\.payout_ref !== null/);
  assert.match(rejection, /value\.tx_hash !== null[\s\S]*?String\(value\.request_id\) !== String\(item\.id\)[\s\S]*?value\.query_id !== reservation\.query_id/);
  assert.match(rejection, /throw new Error\("WITHDRAWAL_PAYOUT_EVIDENCE_INVALID"\);[\s\S]*?noteServerReservation\(item\.id, false\)/);
});

test("payout reservation does not invalidate the wallet context; definite pre-dispatch errors restore the attempt", () => {
  const transport = read("queries/useAdminLinkedTransport.ts");
  const page = read("pages/admin/withdrawals.tsx");
  assert.match(page, /cmp8\(reservation\.amount_efhc, item\.amount_efhc\) !== 0/);
  assert.doesNotMatch(page, /reservation\.amount_efhc !== item\.amount_efhc/);
  const sdk = read("lib/tonconnect.ts");
  const reserve = transport.slice(transport.indexOf("onSuccess: async"), transport.indexOf("return useCallback", transport.indexOf("onSuccess: async")));
  assert.ok(reserve.indexOf("payout-reserve") < reserve.indexOf("invalidateQueries"));
  assert.match(reserve, /payout-reserve[^\n]*return;/);
  const flow = page.slice(page.indexOf("async function executeWalletPayout"), page.indexOf("async function payWithWallet"));
  assert.match(flow, /validateServerPayoutAttempt[\s\S]*?bindEfhcWithdrawPayoutIntent[\s\S]*?catch \(error\)[\s\S]*?submitPayoutRejection\(item, reservation, "client_not_dispatched"\)[\s\S]*?sendTransaction\(boundTx\)/);
  assert.match(flow, /reservation\.reserved && reservation\.safe_to_send/);
  assert.match(flow, /error instanceof TonConnectNotDispatchedError/);
  assert.match(sdk, /requireGenesisTransactionNetwork\([\s\S]*?throw new TonConnectNotDispatchedError\(error\);[\s\S]*?tonConnectUI\.sendTransaction\(/);
});


test("payout analytics offers five real ranges and short single-row labels", () => {
  const page = read("pages/admin/withdrawals/analytics.tsx");
  const css = read("styles/admin-payout-analytics.module.css");
  const periods = page.split("const PERIODS = [")[1].split("] as const")[0];
  assert.deepEqual([...periods.matchAll(/hours: (\d+), bucket: "([^"]+)", label: "([^"]+)", shortLabel: "([^"]+)"/g)].map(m => [+m[1],m[2],m[3],m[4]]), [
    [24,"hour","24 ч","24 ч"], [168,"day","7 дней","7 д"], [720,"day","30 дней","30 д"],
    [2160,"day","90 дней","90 д"], [4320,"day","180 дней","180 д"],
  ]);
  assert.match(page, /range_hours=\$\{period.hours\}&bucket=\$\{period.bucket\}/);
  assert.match(page, /aria-label=\{option.label\}/);
  assert.match(css, /\.periods\s*\{[^}]*repeat\(5,minmax\(0,1fr\)\)/);
  assert.match(css, /\.shortLabel\s*\{display:none\}/);
  assert.match(css, /@media\(max-width:560px\)\{[^\n]*\.fullLabel \{display:none\}\.shortLabel \{display:inline\}/);
});
