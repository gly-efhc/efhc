import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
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
  assert.match(modal, /void sendTransaction\(ready\.tx\)\.then\(result => \{[\s\S]*?void notifyDirectDepositSubmitted\(\)\.then\(check => \{/);
  assert.match(modal, /if \(check\.state !== "checked"\) return;/);
  assert.match(modal, /refreshConfirmedAccountBalance\(queryClient, globalId, revision,/);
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

test("OWNER: retired client-side deposit polling has no remaining source consumers", () => {
  const root = fileURLToPath(new URL("../../../frontend/src/", import.meta.url));
  const retired = /\b(?:useDirectDepositStatus|readDirectDepositStatus|DirectDepositStatus)\b|queryKeys\s*\.\s*directDeposit\b|queryKeys\s*\[\s*["']directDeposit["']\s*\]/;
  const scan = dir => {
    for (const item of readdirSync(dir,{withFileTypes:true})) {
      const path = join(dir,item.name);
      if (item.isDirectory()) scan(path);
      else if (/\.(?:[cm]?[jt]sx?)$/.test(item.name)) {
        assert.doesNotMatch(readFileSync(path,"utf8"),retired,path);
      }
    }
  };
  scan(root);
  const query = file("../../../frontend/src/queries/useDirectDeposit.ts");
  const service = file("../../../frontend/src/services/directDeposit.service.ts");
  const keys = file("../../../frontend/src/queries/queryKeys.ts");
  assert.match(query,/mutationFn: openDirectDeposit/);
  assert.doesNotMatch(query,/useQuery|refetchInterval/);
  assert.doesNotMatch(keys,/\bdirectDeposit\s*:/);
  assert.match(service,/\/deposit\/direct-open/);
  assert.match(service,/\/deposit\/direct-check/);
  assert.doesNotMatch(service,/getProfileBalanceHistoryPage/);
});
