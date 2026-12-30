import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import test from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const root = new URL("../../../frontend/src/", import.meta.url);
const read = path => readFileSync(new URL(path, root), "utf8");
const currencies = ["GRAM", "USDT", "EFHC"];
const d8 = "900719925474099299.12345678";
const d9 = "0.000000001";
const d6 = "1.234567";
const sample = () => ({
  period: "7d", as_of: "2026-12-30T00:20:00Z", period_start: "2026-12-23T00:20:00Z",
  history_scope: "retained_verified",
  receipts: currencies.map((currency, i) => ({
    currency, paid: [d9,d6,d8][i], efhc_received: i === 0 ? d8 : "0.00000000",
    legacy_gram_paid_d8: i === 0 ? "1.00000001" : null,
  })),
  receipts_total_efhc_received: d8,
  vip_income: currencies.map((currency, i) => ({
    currency, paid: [d9,d6,d8][i], legacy_gram_paid_d8: i === 0 ? "0.00000000" : null,
  })),
  withdrawals: { paid_efhc: "0.00000000", pending_held_efhc: d8 },
  generation: { credited_efhc: d8, generated_kwh_total: null, pending_kwh: "0.00000000" },
  bonuses: { awarded_efhcb: d8, outstanding_efhcb: null },
  snapshot: { as_of: "2026-12-30T00:20:00Z", bank_reserve_efhc: d8,
    users_main_efhc: d8, users_bonus_efhc: null, circulation_efhc: d8 },
});

test("economy replaces the retired manual Workbench without adding a write path", () => {
  assert.equal(existsSync(new URL("pages/admin/economy.tsx",root)),true);
  assert.equal(existsSync(new URL("pages/admin/api-workbench.tsx",root)),false);
  assert.equal(existsSync(new URL("lib/adminRouteCatalog.ts",root)),false);
  const home = read("pages/admin/index.tsx");
  assert.match(home, /href: "\/admin\/economy", label: "Экономика проекта"/);
  assert.doesNotMatch(home,/api-workbench|Workbench/);
  assert.doesNotMatch(read("features/admin/AdminSystemDiagnosticsPage.tsx"),/api-workbench|Workbench/);
  const registry=read("lib/adminThemePageRegistry.ts");
  assert.match(registry, /"\/admin\/economy": "ADM-17"/);
  assert.doesNotMatch(registry, /"[^"]+": "ADM-16"/);
  const page=read("pages/admin/economy.tsx");
  assert.match(page,/refreshBankSnapshot=\{false\}/);
  assert.match(page,/ctx\.isAdmin !== true/);
  assert.match(page,/ADMIN_REPORTS_ECONOMY_PATH[\s\S]*?"GET", \{\}, "live"/);
  assert.match(page,/return \(\) => \{ active = false; \}/);
  assert.doesNotMatch(page,/["'](?:POST|PUT|PATCH|DELETE)["']|setInterval\(|Number\(|parseFloat\(|JSON\.stringify\(/);
  assert.match(page,/data-admin-economy-flow/);
  assert.match(page,/data-admin-economy-current/);
  assert.match(page,/AdminDecimalText/);
  assert.match(page,/legacy_gram_paid_d8/);
});

test("economy transport preserves exact per-currency strings and distinguishes null from true zero", () => {
  const {parseAdminEconomyResponse}=sourceRuntime().load("lib/api/generated/adminSeamValidators");
  const fixture=sample(), result=parseAdminEconomyResponse(fixture);
  assert.equal(result.receipts[0].paid,d9);
  assert.equal(result.receipts[0].legacy_gram_paid_d8,"1.00000001");
  assert.equal(result.receipts[1].paid,d6);
  assert.equal(result.receipts[2].paid,d8);
  assert.equal(result.generation.generated_kwh_total,null);
  assert.equal(result.withdrawals.paid_efhc,"0.00000000");
  const unrepresentable=sample(); unrepresentable.receipts[1].paid=null;
  assert.equal(parseAdminEconomyResponse(unrepresentable).receipts[1].paid,null);
  const signed=sample(); signed.snapshot.bank_reserve_efhc="-0.00000001";
  assert.equal(parseAdminEconomyResponse(signed).snapshot.bank_reserve_efhc,"-0.00000001");
  for(const alter of [
    x=>x.receipts[0].paid="0.00000001",
    x=>x.receipts[1].paid="1.2345678",
    x=>x.receipts[2].paid=1,
    x=>x.receipts[1].legacy_gram_paid_d8="1.00000000",
    x=>x.receipts[1].currency="GRAM",
    x=>x.vip_income.pop(),
    x=>x.generation.credited_efhc="-1.00000000",
    x=>x.withdrawals.paid_efhc=null,
    x=>x.snapshot.users_bonus_efhc="0.00000000",
    x=>x.as_of="bad",
    x=>x.snapshot.as_of="2026-12-31T00:20:00Z",
    x=>x.period_start=null,
  ]) {
    const bad=sample(); alter(bad);
    assert.throws(()=>parseAdminEconomyResponse(bad));
  }
  const all=sample(); all.period="all"; all.period_start=null;
  assert.equal(parseAdminEconomyResponse(all).period,"all");
  const service=read("services/adminLinked.service.ts");
  assert.match(service,/method === "GET" && clean === ADMIN_REPORTS_ECONOMY_PATH[\s\S]*?return parseAdminEconomyResponse\(value\)/);
});
