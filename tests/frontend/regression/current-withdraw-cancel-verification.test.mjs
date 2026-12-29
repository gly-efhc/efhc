import assert from "node:assert/strict";
import {readFileSync, readdirSync} from "node:fs";
import {test} from "node:test";
const root = new URL("../../../", import.meta.url);
const read = p => readFileSync(new URL(p, root), "utf8");

test("withdrawal cancellation shows verification without claiming a refund or enabling another request", () => {
  const page = read("frontend/src/pages/withdraw.tsx");
  assert.match(page, /latest\.pendingRequests\.some\(\(item\) => item\.id === requestId && item\.status === "PENDING" && !item\.cancel_requested\)/);
  const cancel = page.split("async function cancelWithdraw")[1].split("return (")[0];
  assert.match(cancel, /const result = await cancelWithdrawMutation\.mutateAsync/);
  assert.match(cancel, /if \(result\.status === "CANCELED"\) toast\(t\("withdraw\.toast_canceled"\), "success"\)/);
  assert.match(cancel, /else if \(result\.cancel_requested\) toast\(t\("withdraw\.cancel_verifying"\), "info"\)/);
  assert.match(page, /item\.status === "PENDING" && item\.cancel_requested === true/);
  assert.match(page, /cancellationPending \? t\("withdraw\.cancel_verifying"\) : statusLabel\(item\.status\)/);
  assert.match(page, /item\.status === "PENDING" && !cancellationPending \?/);
  assert.match(read("frontend/src/lib/api/generated/economicUserSeamValidators.ts"), /cancel_requested: z\.boolean\(\)\.optional\(\)/);
  const localeDir = new URL("frontend/public/locale/", root);
  const locales = readdirSync(localeDir).filter(name=>name.endsWith(".json"));
  assert.ok(locales.length >= 20);
  assert.ok(JSON.parse(read("frontend/src/lib/portuguese-brazil.json"))["withdraw.cancel_verifying"]);
  for (const path of locales) {
    const dictionary = JSON.parse(readFileSync(new URL(path, localeDir), "utf8"));
    assert.ok(dictionary["withdraw.cancel_verifying"], path);
  }
});
