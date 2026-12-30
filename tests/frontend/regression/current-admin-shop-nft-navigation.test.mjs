import { compileTestSource } from "../helpers/test-compiler.mjs";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "node:test";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { Address } = require("@ton/core/dist/address/Address");

const read = file => readFileSync(new URL("../../../frontend/src/" + file, import.meta.url), "utf8");

test("Order analytics is read only and VIP issuance remains separate", () => {
  const shop = read("pages/admin/shop.tsx");
  assert.doesNotMatch(shop, /forceFulfillOrder|Принудительно исполнить заказ|href="\/admin\/vip-nft"/);
  assert.match(shop, /<Modal surface="admin-centered" open=\{Boolean\(selectedOrder\)\}/);
  assert.match(read("pages/admin/index.tsx"), /href: "\/admin\/vip-nft"/);
  assert.match(read("pages/admin/vip-nft.tsx"), /AdminVipNftRequestsPanel/);
});

test("Delayed order pages cannot resurrect another applied owner or reset", async () => {
  const shop = read("pages/admin/shop.tsx");
  const source = shop.slice(
    shop.indexOf("function createOrderReadEpoch("),
    shop.indexOf("function provenOrder("),
  );
  const mod = { exports: {} };
  new Function("module", "exports", "require", compileTestSource(
    source.replace("function createOrderReadEpoch", "export function createOrderReadEpoch"),
  ))(mod, mod.exports, require);
  const gate = mod.exports.createOrderReadEpoch();
  const applied = [];
  const a = gate.begin();
  assert.equal(gate.claim(a, "cursor-A"), true);
  assert.equal(gate.claim(a, "cursor-A"), false);
  let resolveA;
  const delayedA = new Promise(resolve => { resolveA = resolve; });
  const oldPage = delayedA.then(rows => {
    if (gate.isCurrent(a)) applied.push(...rows);
  });
  const b = gate.begin();
  applied.push("owner-B");
  resolveA(["owner-A"]);
  await oldPage;
  assert.deepEqual(applied, ["owner-B"]);
  assert.equal(gate.claim(b, "cursor-B"), true);
  let resolveB;
  const delayedB = new Promise(resolve => { resolveB = resolve; });
  const oldB = delayedB.then(rows => {
    if (gate.isCurrent(b)) applied.push(...rows);
  });
  gate.begin(); // explicit Reset
  applied.length = 0;
  resolveB(["owner-B-more"]);
  await oldB;
  assert.deepEqual(applied, []);
  assert.match(shop, /ownerReadEpoch\.current\.begin\(\);\s*setSelectedUserOrdersLoading\(false\)/);
  const loader = shop.split("async function loadUserOrders(")[1].split("async function runUniversalOrderSearch")[0];
  assert.match(loader, /if \(!gate\.isCurrent\(epoch\)\) return;[\s\S]*?setSelectedUserOrders\(current/);
  assert.match(loader, /if \(gate\.isCurrent\(epoch\)\) \{\s*if \(append\) setSelectedUserOrdersLoading\(false\)/);
  const list = shop.split("async function loadOrders(")[1].split("function appendOrders")[0];
  assert.match(list, /if \(!gate\.isCurrent\(epoch\)\) return;[\s\S]*?setOrders\(current/);
});

test("VIP issuance opens a compact decision without automatic navigation or free-form notes", () => {
  const panel = read("components/admin/AdminVipNftRequestsPanel.tsx");
  const decision = panel.split("async function decide(decision: DecisionKind)")[1]
    .split("\n  async function resolveAuditWallets")[0];
  assert.match(decision, /await load\(\)/);
  assert.match(decision, /NFT_REQUEST_WRONG_RECIPIENT: "Неправильный получатель"/);
  assert.match(decision, /finally \{\s*deciding\.current = false;\s*setBusy\(false\)/);
  assert.match(panel, /<span className=\{styles\.label\}>ID транзакции<\/span>/);
  assert.doesNotMatch(panel, /Хеш передачи NFT/);
  assert.match(decision, /closeDecision\(\)/);
  assert.match(decision, /const cleanedReason = VIP_DECISION_REASONS\[decision\]/);
  assert.match(decision, /reasonKind !== decision/);
  assert.doesNotMatch(decision, /buyerWalletLoading|!publicDeliveryWallet/);
  assert.match(panel, /setReasonKind\(normalizedStatus\(item\) === "PAID_PENDING_MANUAL" \? "issued" : ""\)/);
  assert.match(panel, /disabled=\{busy \|\| reasonKind === "rejected"\}\s*onClick=\{\(\) => void decide\("issued"\)\}/);
  assert.match(panel, /requestRef\.current<BuyerWalletProfile>/);
  assert.doesNotMatch(panel, /\[request, decisionOpen/);
  assert.doesNotMatch(decision, /setSearchInput|setSearchQuery|setFilter|autoOpenNext/);
  assert.doesNotMatch(panel, /GETGEMS_VIP_COLLECTION_URL|Порядок выдачи VIP NFT|autoOpenNextRef|<textarea/);
  assert.match(panel, /data-admin-vip-auto-open-next="false"/);
  assert.match(panel, /publicRecipientAddress\(effectiveDeliveryWallet\)/);
  assert.match(panel, /await navigator\.clipboard\.writeText\(publicDeliveryWallet\)/);
  assert.match(panel, /if \(!decisionOpen \|\| !globalId \|\| orderDeliveryWallet \|\| payerWallet\)/);
  assert.match(panel, /profile\.global_id \|\| ""\) !== String\(globalId\)/);
  assert.match(panel, /buyerWallet && buyerWallet\.globalId === selectedGlobalIdValue/);
  assert.match(panel, /<dl[^>]*data-admin-vip-terminal-audit=[\s\S]*?selected\.nft_delivery\?\.reason[\s\S]*?selected\.nft_delivery\?\.decided_at[\s\S]*?selected\.nft_delivery\?\.delivery_tx_hash[\s\S]*?<\/dl>/);
  const style = read("components/admin/AdminVipNftRequestsPanel.module.css");
  assert.match(style, /align-items: center !important/);
  assert.match(style, /background: var\(--efhc-admin-active-plane, #000\) !important/);
  assert.match(style, /:has\(\.decision\) > :global\(\.efhc-modal-sheet\) \{\s*transform:none!important;/);
  assert.match(style, /:has\(\.decision\) :global\(\.efhc-modal-header\) \{\s*pointer-events:none;/);
  assert.match(panel, /data-empty=\{!notice \? "true" : undefined\}/);
  assert.doesNotMatch(panel, /active: decisionOpen && selectedId/);
  assert.match(style, /\.queue :global\(button\.efhc-admin-compact-operation-row:is\(:focus,:active,\[data-active="true"\]\)\) \{\s*outline:0!important;/);
});

test("public VIP recipient preserves account identity and rejects malformed or wrong-chain references", () => {
  const compiled = compileTestSource(read("lib/ton/publicRecipientAddress.ts"));
  const load = chain => {
    const mod = { exports: {} };
    const localRequire = name => {
      if (name === "./testnet-guard") return { GENESIS_WALLET_CHAIN: chain, TON_TESTNET_CHAIN: "-3" };
      return require(name);
    };
    new Function("module", "exports", "require", compiled)(mod, mod.exports, localRequire);
    return mod.exports.publicRecipientAddress;
  };
  const raw = "0:" + "ab".repeat(32);
  const account = Address.parseRaw(raw);
  const bounceable = account.toString({ bounceable: true, urlSafe: true, testOnly: false });
  const testAddress = account.toString({ bounceable: true, urlSafe: true, testOnly: true });
  const mainnet = load("-239");
  const friendly = mainnet(raw);
  assert.match(friendly, /^UQ[A-Za-z0-9_-]{46}$/);
  assert.equal(mainnet(bounceable), friendly);
  assert.ok(Address.parseFriendly(friendly).address.equals(account));
  assert.equal(Address.parseFriendly(friendly).isBounceable, false);
  assert.equal(mainnet(testAddress), null);
  assert.equal(mainnet(raw + "ff"), null);
  assert.equal(mainnet("0:bad"), null);
  assert.equal(mainnet(friendly.slice(0, -1) + (friendly.endsWith("A") ? "B" : "A")), null);
  // A stale network override cannot make the public recipient Testnet.
  assert.equal(load("-3")(raw), friendly);
  assert.equal(load("-3")(testAddress), null);
});

test("Admin order analytics header uses confirmed server counts and distinct revenue currencies",()=>{
 const shop=read("pages/admin/shop.tsx");
 const home=read("pages/admin/index.tsx");
 assert.match(home,/label: "Аналитика заказов"/);
 const analytics=shop.split('data-admin-order-analytics="confirmed-only"')[1].split('title="Поиск заказа"')[0];
 for(const key of ["confirmed_count","packages_count","vip_count","awaiting_nft_count","gram_revenue","usdt_revenue","internal_efhc"])assert.ok(analytics.includes(key),key);
 assert.match(analytics,/grid-cols-2/);
 assert.match(analytics,/data-admin-order-revenue-currencies="separate"/);
 assert.match(analytics,/orderCounters\?\.analytics\?\.\[key\] \?\? "—"/);
 assert.match(shop,/await Promise\.all\(\[loadOrders\(\), loadOrderCounters\(\)\]\)/);
 assert.match(shop,/analytics_only=true/);
 assert.match(shop,/limit: "20", paid_only: "true", global_id: globalId/);
 assert.doesNotMatch(shop,/while \(rows.length < 20\)/);
 assert.match(shop,/useState<AdminLogExportRows>\("100"\)/);
 assert.doesNotMatch(analytics,/Подтверждённые возвраты/);
});


test("VIP issuance uses the existing payout geometry without nested search or framed rows", () => {
  const panel = read("components/admin/AdminVipNftRequestsPanel.tsx");
  const css = read("styles/admin-theme03-canon.css");
  const primitives = read("styles/admin-primitives.css");
  assert.match(panel, /efhc-admin-withdraw-summary-grid efhc-admin-withdraw-mobile_kpis/);
  assert.match(panel, /<AdminKpiCard key=\{id\}/);
  assert.match(panel, /<section[^>]*aria-label="Поиск и экспорт заявок VIP NFT"[\s\S]*?data-admin-vip-audit-download[\s\S]*?<\/section>\s*<AdminListShell/);
  assert.match(panel, /withdrawalStyles\.statusControls/);
  assert.doesNotMatch(panel, /data-admin-summary-layout="compact-stack"|data-admin-list-density="compact-framed"|data-admin-global-id-search-canon=/);
  assert.match(panel, /className="efhc-admin-withdrawal-payout-list"/);
  assert.match(primitives, /ADM-03"\],\[data-admin-page-marker="ADM-11"\]\) \.efhc-admin-withdraw-summary-grid \{ display:grid; grid-template-columns:repeat\(2,minmax\(0,1fr\)\)/);
  assert.match(css, /ADM-03"\],\[data-admin-page-marker="ADM-11"\]\) \.efhc-admin-withdraw-mobile_kpis \.efhc-admin-ui-kpi \{/);
  assert.match(css, /data-admin-vip-search-panel="compact"\] \{[^}]+border:0;/);
});

test("NFT issuance comments remain Russian in Admin and localize to the buyer's language", () => {
  const panel = read("components/admin/AdminVipNftRequestsPanel.tsx");
  const shop = read("features/browser-shop/BrowserShopPage.tsx");
  assert.match(panel, /issued: "VIP NFT передан пользователю"/);
  assert.match(panel, /rejected: "Заявка отклонена"/);
  assert.match(shop, /t\(selectedOrder\.status === "REJECTED" \? "portal\.browser_shop\.vip_delivery_rejected" : "portal\.browser_shop\.vip_delivery_issued"\)/);
  const localeRoot = new URL("../../../frontend/public/locale/", import.meta.url);
  const locales = readdirSync(localeRoot).filter(name => name.endsWith(".json"));
  assert.ok(locales.includes("pt.json"));
  for (const locale of locales) {
    const dict = JSON.parse(readFileSync(new URL(locale, localeRoot), "utf8"));
    assert.ok(dict["portal.browser_shop.vip_delivery_issued"], locale);
    assert.ok(dict["portal.browser_shop.vip_delivery_rejected"], locale);
  }
});

test("Order analytics exposes one compact export group and never broadens a search", () => {
  const shop = read("pages/admin/shop.tsx");
  const source = shop.slice(shop.indexOf("function isExactGlobalId("), shop.indexOf("export default function AdminShopPage("));
  const mod = { exports: {} };
  new Function("module", "exports", "require", compileTestSource(
    source.replace("function resolveOrderExportTarget", "export function resolveOrderExportTarget"),
  ))(mod, mod.exports, require);
  const resolve = mod.exports.resolveOrderExportTarget;
  const base = { restored: true, loading: false, selectedGlobalId: "", searchedGlobalId: "", input: "",
    applied: "", searchState: "idle", hasSearchedOrder: false, hasOwnerRows: false, rows: "100" };
  assert.deepEqual(resolve(base), { scope: "orders", rows: "100" });
  assert.deepEqual(resolve({ ...base, rows: "1000" }), { scope: "orders", rows: "1000" });
  const scoped = { ...base, selectedGlobalId: "0000000042", searchedGlobalId: "0000000042",
    input: "0000000042", applied: "0000000042", searchState: "found", hasOwnerRows: true };
  assert.deepEqual(resolve(scoped), { scope: "user_orders", rows: "all", global_id: "0000000042" });
  assert.deepEqual(resolve({ ...scoped, input: "UQ-provider", applied: "UQ-provider" }),
    { scope: "user_orders", rows: "all", global_id: "0000000042" });
  for (const stale of [
    { ...scoped, input: "0000000043" }, { ...scoped, input: "" }, { ...scoped, searchedGlobalId: "0000000043" },
    { ...scoped, loading: true }, { ...scoped, hasOwnerRows: false, searchState: "empty" },
    { ...base, input: "#123", hasSearchedOrder: true, searchState: "found" },
    { ...base, hasSearchedOrder: true, searchState: "found" }, { ...base, restored: false },
  ]) assert.equal(resolve(stale), null);
  const search = shop.split('title="Поиск заказа"')[1].split('title="Логи заказов"')[0];
  assert.doesNotMatch(search, /Скачать (JSON|CSV|XLSX) по Global ID|data-admin-orders-selected-global-export/);
  assert.match(search, /border: 0, padding: 0, background: "transparent", boxShadow: "none"/);
  assert.equal((shop.match(/data-admin-shop-orders-log-export=/g) || []).length, 1);
  const logs = shop.split('title="Логи заказов"')[1].split('title="Заказы"')[0];
  for (const format of ["json", "csv", "xlsx"]) assert.ok(logs.includes('exportPaidOrders("' + format + '")'));
  assert.match(logs, /orderExportTarget\?\.scope === "user_orders" \? "all" : ordersExportRows/);
  assert.match(shop, /downloadNativeAdminLog\(\{\s*\.\.\.orderExportTarget, format,/);
});
