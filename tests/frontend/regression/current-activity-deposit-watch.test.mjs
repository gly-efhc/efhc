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

test("only an explicit successful wallet submission signals the server", () => {
  const modal = file("../../../frontend/src/components/DepositModal.tsx");
  const layout = file("../../../frontend/src/components/Layout.tsx");
  const service = file("../../../frontend/src/services/directDeposit.service.ts");
  assert.doesNotMatch(layout, /runSharedDepositCheck|notifyDirectDepositSubmitted/);
  assert.match(modal, /void sendTransaction\(ready\.tx\)\.then\(\(\) => \{[\s\S]*?void notifyDirectDepositSubmitted\(\)\.catch\(\(\) => undefined\);\s*\}\)\.catch/);
  assert.equal((modal.match(/notifyDirectDepositSubmitted\(\)/g) || []).length, 1);
  assert.match(service, /body: \{ submitted: true \}/);
});

test("GENESIS TEST exact deposit-check POST keeps guest CSRF and does not grant generic financial writes", () => {
  const transport = file("../../../frontend/src/demo/transport.ts");
  assert.match(transport, /const guestActivityWrite/);
  assert.match(transport, /normalized\.split\("\?"\)\[0\] === "\/api\/deposit\/direct-check"/);
  assert.match(transport, /guestTonProofWrite \|\| guestActivityWrite/);
  assert.match(transport, /headers\["X-EFHC-Test-CSRF"\] = await sessionCsrf\(\)/);
});
