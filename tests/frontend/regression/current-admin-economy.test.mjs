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


test("monthly archive preserves exact decimal strings and rejects duplicate months", () => {
  const {parseAdminEconomyMonthlyResponse}=sourceRuntime().load("lib/api/generated/adminSeamValidators");
  const month={
    month_start:"2026-11-01", period_end:"2026-12-01",
    computed_at:"2026-12-01T00:05:00Z", external_proof_coverage:"expired_possible",
    gram_paid:null,
    gram_legacy_paid:null,
    usdt_paid:null,
    efhc_paid:null,
    gram_received:null,
    usdt_received:null,
    efhc_received:null,
    receipts_total:null,
    vip_gram_paid:null,
    vip_gram_legacy_paid:null,
    vip_usdt_paid:null,
    vip_efhc_paid:null,
    withdrawals_paid:null,
    generation_credited:null,
    bonus_awarded:null,
    stock_reserve:null,
    stock_users_main:null,
    stock_users_bonus:null,
    stock_circulation:null,
    stock_generated_kwh:null,
    stock_pending_kwh:null,
    stock_pending_held:null,
  };
  month.gram_paid=d9; month.vip_usdt_paid=d6; month.generation_credited=d8;
  const result=parseAdminEconomyMonthlyResponse({months:[month],next_before:null});
  assert.equal(result.months[0].gram_paid,d9);
  assert.equal(result.months[0].generation_credited,d8);
  assert.equal(result.months[0].stock_reserve,null);
  assert.throws(()=>parseAdminEconomyMonthlyResponse({months:[month,month],next_before:null}));
  assert.throws(()=>parseAdminEconomyMonthlyResponse({months:[{...month,period_end:"2026-12-02"}],next_before:null}));
  assert.throws(()=>parseAdminEconomyMonthlyResponse({months:[{...month,gram_paid:d8}],next_before:null}));
  assert.match(read("pages/admin/economy.tsx"),/data-admin-economy-monthly/);
});

test("economy shows the bank picture first, retains exact transport and keeps monthly details compact", () => {
  const page = read("pages/admin/economy.tsx");
  assert.match(page, /formatEconomyAmount/);
  assert.match(page, /data-admin-economy-statement/);
  assert.ok(page.indexOf("data-admin-economy-current") < page.indexOf("data-admin-economy-flow"));
  assert.match(page, /<details[^>]*className=\{styles\.monthlyDetails\}/);
  assert.match(page, /snapshot\.new_obligations_efhcm/);
  assert.match(page, /snapshot\.fixed_obligations_efhcm/);
  assert.match(page, /snapshot\.panel_spent_efhc/);
  const {formatEconomyAmount}=sourceRuntime().load("lib/adminEconomyAmount");
  assert.equal(formatEconomyAmount(d8), "900719925474099299");
  assert.equal(formatEconomyAmount("0.10000000"), "0.10");
  assert.equal(formatEconomyAmount("-0.00000001"), "−<0.01");
  assert.equal(formatEconomyAmount("0.00000000"), "0");
  assert.equal(formatEconomyAmount("1.00000000"), "1");
  assert.equal(formatEconomyAmount("8.12345678"), "8");
  const {parseAdminEconomyResponse}=sourceRuntime().load("lib/api/generated/adminSeamValidators");
  const value=sample();
  value.snapshot.new_obligations_efhcm="-1.00000001";
  value.bank_statement={opening_efhc:"10.00000000",credit_efhc:"4.00000000",
    debit_efhc:"3.00000000",closing_efhc:"11.00000000"};
  const result=parseAdminEconomyResponse(value);
  assert.deepEqual(result.bank_statement,value.bank_statement);
  assert.equal(result.snapshot.new_obligations_efhcm,"-1.00000001");
  value.bank_statement.credit_efhc="-4.00000000";
  assert.throws(()=>parseAdminEconomyResponse(value));
});

test("system health retains actual checks without the retired Workbench instructions", () => {
  const health=read("components/admin/AdminSystemHealthDashboardRuntime.tsx");
  assert.doesNotMatch(health,/Что делать при проблеме|Admin API Workbench/);
  assert.match(health,/Карта состояния/);
  assert.match(health,/Последняя проверка/);
});

test("system removes the duplicate Reports tool, not real diagnostics", () => {
  const system=read("features/admin/AdminSystemDiagnosticsPage.tsx");
  assert.doesNotMatch(system,/AdminActionGrid|title="Инструменты"/);
  assert.match(system,/AdminDailyReportControl/);
  assert.match(system,/AdminStorageStatusCard/);
});

test("health refresh action aligns right and the check timestamp is centered", () => {
  const health=read("components/admin/AdminSystemHealthDashboardRuntime.tsx");
  assert.match(health,/centerActions/);
  assert.match(health,/text-center[^"\n]*">Последняя проверка/);
  assert.match(read("components/admin/AdminSectionCard.tsx"),/props.centerActions/);
});


test("year projection survives linked transport and validates scope without coercion", () => {
  const { parseAdminEconomyYearResponse } = sourceRuntime().load("lib/adminEconomyYearReport");
  const metricKeys = ["gram_paid","gram_legacy_paid","usdt_paid","efhc_paid",
    "gram_received","usdt_received","efhc_received","receipts_total",
    "vip_gram_paid","vip_gram_legacy_paid","vip_usdt_paid","vip_efhc_paid",
    "withdrawals_paid","generation_credited","bonus_awarded",
    "stock_reserve","stock_users_main","stock_users_bonus","stock_circulation",
    "stock_generated_kwh","stock_pending_kwh","stock_pending_held",
    "stock_actual_mass","stock_panel_spent","stock_converted_kwh",
    "stock_new_obligations","stock_fixed_obligations","stock_integrity_delta",
    "bank_opening","bank_credit","bank_debit","bank_closing"];
  const blank = Object.fromEntries(metricKeys.map(key=>[key,null]));
  const fixture = () => ({
    months:[], next_before:null, year_report:{
      year:2027, period_start:"2027-01-01", period_end:"2027-02-14",
      expected_months:2, coverage:"expired_possible",
      periods:[{
        month_start:"2027-01-01", period_end:"2027-02-01",
        computed_at:"2027-02-01T00:05:00Z", state:"closed", coverage:"retained_verified",
        stock_as_of:"2027-02-01T00:05:00Z", pending_as_of:null,
        values:{...blank, generation_credited:d8, stock_reserve:"100.00000000"},
      },{
        month_start:"2027-02-01", period_end:"2027-02-14",
        computed_at:"2027-02-14T10:05:00Z", state:"partial", coverage:"expired_possible",
        stock_as_of:null, pending_as_of:null,
        values:{...blank, generation_credited:"0.00000000", gram_paid:d9},
      }],
      missing_months:[], values:{...blank, generation_credited:d8, gram_paid:d9, stock_reserve:"100.00000000"},
      stock_as_of:"2027-02-01T00:05:00Z", pending_as_of:null,
      partial_fields:metricKeys.filter(key=>!key.startsWith("stock_") && !key.startsWith("bank_")),
    },
  });
  const good=parseAdminEconomyYearResponse(fixture(),"2027");
  assert.equal(good.year_report.values.generation_credited,d8);
  assert.equal(good.year_report.values.gram_paid,d9);
  assert.equal(good.year_report.values.stock_reserve,"100.00000000");
  assert.equal(good.year_report.periods[1].values.generation_credited,"0.00000000");
  for (const alter of [
    r=>r.periods[0].values.gram_paid=0,
    r=>r.periods[1].values.stock_reserve="1.00000000",
    r=>r.values.stock_reserve="99.00000000",
    r=>r.values.bonus_awarded="0.00000000",
    r=>r.periods[1].period_end="2027-02-15",
    r=>r.periods[1].computed_at="2027-02-13T10:05:00Z",
    r=>r.periods[1].month_start="2027-01-01",
    r=>r.missing_months.push("2027-01-01"),
    r=>r.partial_fields.pop(),
    r=>r.periods.pop(),
    r=>r.expected_months=3,
  ]) {
    const bad=fixture(); alter(bad.year_report);
    assert.throws(()=>parseAdminEconomyYearResponse(bad,"2027"));
  }
  assert.throws(()=>parseAdminEconomyYearResponse(fixture(),"2026"));
  assert.match(read("services/adminLinked.service.ts"), /clean === ADMIN_REPORTS_ECONOMY_MONTHLY_PATH[\s\S]*?params\.has\("year"\)[\s\S]*?parseAdminEconomyYearResponse\(value,[\s\S]*?return parseAdminEconomyMonthlyResponse\(value\)/);
});
