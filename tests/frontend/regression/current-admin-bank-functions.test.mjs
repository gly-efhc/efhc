import assert from "node:assert/strict";
import test from "node:test";
import { existsSync, readFileSync } from "node:fs";
const read = path => readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");

test("Bank functions occupy the Logs card action and require a current authenticated Admin grant", () => {
  const bank = read("pages/admin/bank.tsx");
  assert.match(bank, /title="Логи Банка" actions=\{owner && adminAccess === "allowed"/);
  assert.match(bank, /auth.status === "authenticated"/);
  assert.match(bank, /cachedAdminView\(owner\)/);
  assert.match(bank, /functionsOwner === owner[\s\S]*?<AdminBankFunctionsModal/);
  assert.equal(existsSync(new URL("../../../frontend/src/pages/admin/emergency.tsx", import.meta.url)), false);
});

test("One Bank modal preserves the original emergency confirmation, live session and write contract", () => {
  const source = read("components/admin/AdminBankFunctionsModal.tsx");
  assert.equal((source.match(/<Modal\b/g) || []).length, 1);
  assert.doesNotMatch(source, /<AdminPromptModal/);
  assert.match(source, /confirm.trim\(\) === CONFIRM_PHRASE/);
  assert.match(source, /isAdminSessionCurrent\(session\) && cachedAdminView\(owner\) === "allowed"/);
  assert.match(source, /busyRef.current \|\| !ready \|\| !mode \|\| !current\(\)/);
  assert.match(source, /ADMIN_BANK_MINT_PATH : ADMIN_BANK_BURN_PATH/);
  assert.match(source, /ensureAdminBankMutationRequest\(\{ amount, reason: reason.trim\(\) \}\)/);
  assert.match(source, /"POST", \{ idempotencyKey, body, beforeSend: current \}/);
  assert.match(source, /if \(!result.ok\) throw/);
});
