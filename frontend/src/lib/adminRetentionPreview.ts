import type {
  AdminRetentionPreviewResponse,
  RetentionHistoryTable,
} from "./api/generated/adminSeams";
import { parseAdminStorageStatus } from "./adminStorageStatus";

const names = [
  "efhc_transfers_log", "payment_intents", "shop_orders",
  "withdraw_requests", "withdraw_outcome_events", "ton_inbox_logs",
] as const;
const limit = 9223372036854775807n;
function invalid(): never {
  throw new Error("ADMIN_RETENTION_PREVIEW_INVALID");
}
function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return invalid();
  return value as Record<string, unknown>;
}
function bytes(value: unknown): string | null {
  if (value === null) return null;
  if (typeof value !== "string" || !/^(0|[1-9][0-9]{0,18})$/.test(value)
      || BigInt(value) > limit) return invalid();
  return value;
}
function utc(value: unknown): string {
  if (typeof value !== "string" || !/(?:Z|\+00:00)$/.test(value)
      || !Number.isFinite(Date.parse(value))) return invalid();
  return value;
}
function table(value: unknown, cap: number): RetentionHistoryTable {
  const r = object(value);
  const name = names.find(candidate => candidate === r.name);
  if (!name) return invalid();
  const heap = bytes(r.heap_bytes), data = bytes(r.table_bytes);
  const indexes = bytes(r.indexes_bytes), toast = bytes(r.toast_bytes);
  const total = bytes(r.total_bytes);
  if (heap === null || data === null || indexes === null || toast === null || total === null) {
    if ([heap, data, indexes, toast, total].some(v => v !== null)) return invalid();
  } else if (BigInt(heap) > BigInt(data) || BigInt(toast) > BigInt(data)
      || BigInt(data) + BigInt(indexes) !== BigInt(total)) return invalid();
  const age = bytes(r.age_candidate_count), state = r.age_count_state;
  if (state === "exact") {
    if (age === null || BigInt(age) > BigInt(cap)) return invalid();
  } else if (state === "bounded" || state === "unavailable") {
    if (age !== null) return invalid();
  } else return invalid();
  return {name, heap_bytes: heap, table_bytes: data, indexes_bytes: indexes,
    toast_bytes: toast, total_bytes: total, age_candidate_count: age,
    age_count_state: state};
}
export function parseAdminRetentionPreview(value: unknown): AdminRetentionPreviewResponse {
  const r = object(value);
  const observed = utc(r.observed_at), cutoff = utc(r.cutoff_at);
  const cap = r.age_count_limit;
  if (r.minimum_age_days !== 370 || r.cleanup_available !== false
      || r.safe_eligible_count !== "0" || r.safe_eligible_bytes !== "0"
      || r.reason !== "archival_contract_required"
      || typeof cap !== "number" || !Number.isSafeInteger(cap) || cap < 1 || cap > 100000
      || Date.parse(observed) - Date.parse(cutoff) !== 370 * 86400000
      || !Array.isArray(r.tables) || r.tables.length !== names.length) return invalid();
  const tables = r.tables.map(item => table(item, cap));
  if (new Set(tables.map(row => row.name)).size !== names.length) return invalid();
  return {observed_at: observed, cutoff_at: cutoff, minimum_age_days: 370,
    age_count_limit: cap, cleanup_available: false, safe_eligible_count: "0",
    safe_eligible_bytes: "0", reason: "archival_contract_required",
    storage: parseAdminStorageStatus(r.storage), tables};
}
