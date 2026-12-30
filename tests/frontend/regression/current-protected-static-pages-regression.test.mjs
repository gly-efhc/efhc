import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

// OWNER invariant: pages remain present when API/auth/Global ID fails.
const frontend = resolve(dirname(fileURLToPath(import.meta.url)), "../../../frontend");
const protectedPages = [
  "_app.tsx",
  "_document.tsx",
  "admin/ads.tsx",
  "admin/bank.tsx",
  "admin/bonuses.tsx",
  "admin/economy.tsx",
  "admin/efhc-deposits.tsx",
  "admin/hub.tsx",
  "admin/index.tsx",
  "admin/panels.tsx",
  "admin/referrals.tsx",
  "admin/reports.tsx",
  "admin/shop.tsx",
  "admin/system.tsx",
  "admin/tasks.tsx",
  "admin/users.tsx",
  "admin/vip-nft.tsx",
  "admin/withdrawals.tsx",
  "api/public-runtime-config.ts",
  "api/tonconnect-manifest.ts",
  "app.tsx",
  "browser-shop.tsx",
  "browser-shop/orders.tsx",
  "browser-shop/profile.tsx",
  "shop.tsx",
  "shop/orders.tsx",
  "shop/profile.tsx",
  // Legacy public TEST console retired; all active Admin routes remain protected.
  "exchange.tsx",
  "faq.tsx",
  "hub.tsx",
  "index.tsx",
  "panels.tsx",
  "panels/portfolio.tsx",
  "ranks.tsx",
  "referrals.tsx",
  "referrals/my.tsx",
  "tasks.tsx",
  "web-profile.tsx",
  "withdraw.tsx"
];

test("all OWNER-protected React pages exist independent of backend state", () => {
  for (const page of protectedPages) {
    assert.ok(existsSync(resolve(frontend, "src/pages", page)), "Missing protected page: "+page);
  }
});

test("backend/auth failure must not redirect away from a protected Admin route", () => {
  const source = readFileSync(resolve(frontend, "src/pages/_app.tsx"), "utf8");
  assert.doesNotMatch(source, /void router\.replace\((["'])\/\1\)/);
  // Public TEST must not bypass live server authorization for Admin routes.
  assert.doesNotMatch(source, /adminRouteBlocked = isAdminRoute\s*&& !isOpenTestPagesRuntime/);
  assert.match(source, /const adminRouteBlocked = isAdminRoute\s*&& adminGuardCanDecide/);
  assert.match(source, /const adminRouteChecking = isAdminRoute\s*&& !isAdmin/);
  assert.match(source, /authSession\.status === "authenticated"/);
  assert.match(source, /AdminRouteGuardState/);
});

// OWNER 28.12.2026: the unused support page is intentionally retired.
test("OWNER-retired unused pages and aliases are absent; canonical routes remain", () => {
  assert.equal(existsSync(resolve(frontend, "src/pages/support.tsx")), false);
  assert.equal(existsSync(resolve(frontend, "src/queries/useSupport.ts")), false);
  assert.equal(existsSync(resolve(frontend, "src/services/support.service.ts")), false);
  const routes = JSON.parse(readFileSync(resolve(frontend, "../ROUTES.json"), "utf8"));
  for (const route of ["/support", "/referrals/active", "/referrals/inactive", "/ads", "/admin/logs", "/admin/user-history", "/admin/diagnostics", "/admin/emergency", "/admin/api-workbench"]) assert.equal(routes.pages.includes(route), false, route);
  for (const file of ["referrals/active.tsx", "referrals/inactive.tsx", "ads.tsx", "admin/logs.tsx", "admin/user-history.tsx", "admin/diagnostics.tsx", "admin/emergency.tsx", "admin/api-workbench.tsx"]) assert.equal(existsSync(resolve(frontend, "src/pages", file)), false, file);
  for (const route of ["/app", "/referrals/my", "/tasks", "/admin/users", "/admin/reports", "/admin/system", "/admin/bank", "/admin/economy"]) assert.ok(routes.pages.includes(route), route);
  assert.equal(existsSync(resolve(frontend, "src/components/referrals/ReferralListPage.tsx")), false);
  const markers = readFileSync(resolve(frontend, "src/lib/adminThemePageRegistry.ts"), "utf8");
  for (const route of ["/admin/logs", "/admin/user-history", "/admin/diagnostics", "/admin/emergency", "/admin/api-workbench"]) assert.ok(!markers.includes(JSON.stringify(route)), route);
  const themes = readFileSync(resolve(frontend, "src/lib/themePageRegistry.ts"), "utf8");
  for (const route of ["/support", "/referrals/active", "/referrals/inactive", "/ads"]) assert.ok(!themes.includes(JSON.stringify(route)), route);
});
