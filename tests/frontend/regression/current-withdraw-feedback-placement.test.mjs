import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
const source=readFileSync(new URL("../../../frontend/src/pages/withdraw.tsx",import.meta.url),"utf8");
test("withdraw operation feedback belongs to the amount field before wallet action",()=>{
 const form=source.slice(source.indexOf('className="efhc-withdraw-create'),source.indexOf('className="efhc-withdraw-requests-history"'));
 assert.match(form, /<FieldFeedback id="efhc-withdraw-amount-helper" hint=\{minHint\} error=\{fieldError \|\| createError\}/);
 assert.ok(form.indexOf('<FieldFeedback')<form.indexOf('data-withdraw-action="connect-wallet"'));
 assert.doesNotMatch(form,/efhc-withdraw-inline-alert/);
 assert.match(form,/messages=\{\[invalidHint, balanceHint, unknownBalanceHint, \.\.\.createErrorMessages\]\}/);
 assert.match(source,/attempt\.revision === amountRevision\.current/);
 assert.match(source,/attempt\.walletId === primaryWallet\?\.id/);
});
test("list read error belongs to history, not an empty state",()=>{
 const history=source.slice(source.indexOf('className="efhc-withdraw-requests-history"'));
 assert.match(history,/data-withdraw-history-error="true"\>\{historyError\}/);
 assert.match(history,/!showUnconfirmedReadLoading\(withdrawalsQ\) && !historyError && items\.length === 0/);
});
test("unknown balance has its own message while monetary guards remain",()=>{
 assert.match(source,/balanceKnown \? balanceHint : unknownBalanceHint/);
 assert.match(source,/const showAmountIssue = amountIssue !== null && amountIssue !== "missing"/);
 assert.match(source,/!withdrawAmountOk \|\| !withdrawMinOk/);
 assert.match(source,/idempotencyKey: newIdempotencyKey\(\)/);
});
