import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const file = (path) => readFileSync(new URL(path, import.meta.url), "utf8");

test("OWNER: direct deposit dialogue has no separate check action; shared watcher service remains", () => {
  const modal = file("../../../frontend/src/components/DepositModal.tsx");
  const service = file("../../../frontend/src/services/directDeposit.service.ts");
  assert.doesNotMatch(modal, /check-status|checkDepositOnChain|useDirectDepositStatus|runSharedDepositCheck/);
  assert.match(service, /apiRequest<unknown>\("\/deposit\/direct-check", "POST", \{/);
  assert.match(service, /idempotencyKey: crypto\.randomUUID\(\)/);
});

test("shared watcher is driven by authenticated app activity, not a polling timer", () => {
  const layout = file("../../../frontend/src/components/Layout.tsx");
  assert.match(layout, /authSession\.status !== "authenticated"/);
  assert.match(layout, /document\.visibilityState === "hidden"/);
  assert.match(layout, /document\.addEventListener\("visibilitychange", onActivity\)/);
  assert.match(layout, /void runSharedDepositCheck\(\)/);
  const activity = layout.slice(layout.indexOf("// One active authenticated visitor"),
                                layout.indexOf("const \[bottomNavViewportHeight"));
  assert.doesNotMatch(activity, /setInterval|setTimeout/);
});

test("GENESIS TEST exact deposit-check POST keeps guest CSRF and does not grant generic financial writes", () => {
  const transport = file("../../../frontend/src/demo/transport.ts");
  assert.match(transport, /const guestActivityWrite/);
  assert.match(transport, /normalized\.split\("\?"\)\[0\] === "\/api\/deposit\/direct-check"/);
  assert.match(transport, /guestTonProofWrite \|\| guestActivityWrite/);
  assert.match(transport, /headers\["X-EFHC-Test-CSRF"\] = await sessionCsrf\(\)/);
});
