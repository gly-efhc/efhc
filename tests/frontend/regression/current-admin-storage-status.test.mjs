import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const root = new URL("../../../frontend/src/", import.meta.url);
const read = path => readFileSync(new URL(path, root), "utf8");

test("storage card preserves truthful sources, unknown and pressure levels", () => {
  const {parseAdminStorageStatus} = sourceRuntime().load("lib/adminStorageStatus");
  const ts = "2026-12-30T00:00:00Z";
  const volume = (occupied, level) => ({
    source: "render_application", observed_at: ts,
    total_bytes: "10000", occupied_bytes: String(occupied),
    available_bytes: String(10000-occupied), reserved_bytes: "0",
    usage_basis_points: occupied, level,
  });
  const sample = {
    observed_at: ts, runtime_kind: "render", database_bytes: "9007199254740993",
    render_application: volume(8000,"warning"), postgresql_storage: null,
  };
  assert.equal(parseAdminStorageStatus(sample).database_bytes,
    "9007199254740993");
  assert.equal(parseAdminStorageStatus(sample).postgresql_storage,null);
  for (const [n, level] of [
    [7999,"normal"],[8000,"warning"],[8999,"warning"],[9000,"critical"],
  ]) assert.equal(parseAdminStorageStatus({
    ...sample, render_application: volume(n,level),
  }).render_application.level,level);
  for (const bad of [
    {...sample, database_bytes: 1},
    {...sample, render_application: volume(9000,"normal")},
    {...sample, render_application: {...volume(9000,"critical"), available_bytes:"0"}},
    {...sample, postgresql_storage: {...volume(9000,"critical")}},
  ]) assert.throws(()=>parseAdminStorageStatus(bad));
  const card=read("components/admin/AdminStorageStatusCard.tsx");
  assert.match(card,/Файловая система приложения — Render/);
  assert.match(card,/SSD PostgreSQL/);
  assert.match(card,/Недоступно/);
  assert.match(card,/ADMIN_STORAGE_STATUS_PATH[\s\S]*?"GET", \{\}, "live"/);
  assert.doesNotMatch(card,/setInterval\(|["'](?:POST|PUT|PATCH|DELETE)["']/);
  assert.match(card,/return \(\) => \{ active = false; \}/);
  assert.match(read("features/admin/AdminSystemDiagnosticsPage.tsx"),
    /<AdminStorageStatusCard refreshRevision=\{refreshRevision\}/);
});
