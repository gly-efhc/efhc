import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const root = new URL("../../../frontend/src/", import.meta.url);
const read = path => readFileSync(new URL(path, root), "utf8");

test("emergency preview preserves exact bytes, zero eligibility and unknown ages", () => {
  const {parseAdminRetentionPreview} = sourceRuntime().load("lib/adminRetentionPreview");
  const names = ["efhc_transfers_log", "payment_intents", "shop_orders",
    "withdraw_requests", "withdraw_outcome_events", "ton_inbox_logs"];
  const ts = "2026-12-30T00:00:00Z";
  const sample = {
    observed_at: ts, cutoff_at: "2025-12-25T00:00:00Z",
    minimum_age_days: 370, age_count_limit: 100000,
    cleanup_available: false, safe_eligible_count: "0", safe_eligible_bytes: "0",
    reason: "archival_contract_required",
    storage: {observed_at: ts, database_storage_relation: "unknown", database_bytes: "9007199254740993",
      application_storage: null, postgresql_storage: null, database_quota:null,
      database_capacity_source:null,database_capacity_bytes: null,
      database_usage_basis_points: null, database_level: null,
      growth_24h: null, growth_7d: null, growth_30d: null, average_daily_growth_bytes: null,
      forecast_to_80_days: null, forecast_to_90_days: null},
    tables: names.map((name, index) => ({name, heap_bytes: "100",
      table_bytes: "9007199254740993", indexes_bytes: "10",
      toast_bytes: "5", total_bytes: "9007199254741003",
      age_candidate_count: index === 0 ? null : "0",
      age_count_state: index === 0 ? "unavailable" : "exact",
    })),
  };
  const parsed = parseAdminRetentionPreview(sample);
  assert.equal(parsed.tables[0].age_candidate_count, null);
  assert.equal(parsed.tables[0].total_bytes, "9007199254741003");
  assert.equal(parsed.safe_eligible_count, "0");
  assert.equal(parsed.storage.postgresql_storage, null);
  for (const bad of [
    {...sample, cleanup_available: true},
    {...sample, safe_eligible_count: "1"},
    {...sample, tables: [...sample.tables.slice(1), sample.tables[1]]},
    {...sample, tables: [{...sample.tables[0], age_count_state: "exact"}, ...sample.tables.slice(1)]},
    {...sample, tables: [{...sample.tables[0], total_bytes: "1"}, ...sample.tables.slice(1)]},
  ]) assert.throws(() => parseAdminRetentionPreview(bad));
  const panel = read("components/admin/AdminRetentionPreviewPanel.tsx");
  assert.match(panel, /Аварийная очистка/);
  assert.match(panel, /Расширить SSD|расширить SSD/);
  assert.match(panel, /ADMIN_RETENTION_PREVIEW_PATH[\s\S]*?"GET", \{\}, "live"/);
  assert.match(panel, /Не подсчитано/);
  assert.doesNotMatch(panel, /["'](?:POST|PUT|PATCH|DELETE)["']|setInterval\(/);
  assert.match(read("pages/admin/reports.tsx"), /<AdminRetentionPreviewPanel\s*\/>/);
});
