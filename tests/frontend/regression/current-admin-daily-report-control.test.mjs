import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(new URL(
  "../../../frontend/src/components/admin/AdminDailyReportControl.tsx",
  import.meta.url,
), "utf8");

test("daily statistics sends a fresh idempotency key for each explicit change", () => {
  assert.match(source, /import \{ newIdempotencyKey \} from "\.\.\/\.\.\/lib\/idempotency";/);
  const mutation = source.slice(source.indexOf("async function change()"));
  assert.match(mutation, /request<unknown>\(path, "PUT", \{\s*body: \{ enabled: !data\.enabled \},\s*idempotencyKey: newIdempotencyKey\(\),\s*\}\)/);
  assert.equal((mutation.match(/request<unknown>\(path, "PUT"/g) || []).length, 1);
  assert.match(mutation, /catch \(reason\)[\s\S]*request<unknown>\(path, "GET"\)/);
});
