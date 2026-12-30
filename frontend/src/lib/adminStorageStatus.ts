import type { AdminStorageStatusResponse, AdminStorageVolume } from "./api/generated/adminSeams";

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("ADMIN_STORAGE_INVALID");
  return value as Record<string, unknown>;
}
function bytes(value: unknown): string {
  if (typeof value !== "string" || !/^(0|[1-9][0-9]{0,18})$/.test(value)
      || BigInt(value) > 9223372036854775807n) throw new Error("ADMIN_STORAGE_INVALID");
  return value;
}
function iso(value: unknown): string {
  if (typeof value !== "string" || !/(?:Z|\+00:00)$/.test(value)
      || !Number.isFinite(Date.parse(value))) throw new Error("ADMIN_STORAGE_INVALID");
  return value;
}
function volume(value: unknown, source: AdminStorageVolume["source"]): AdminStorageVolume | null {
  if (value === null) return null;
  const row = object(value);
  if (row.source !== source) throw new Error("ADMIN_STORAGE_INVALID");
  const total = bytes(row.total_bytes), occupied = bytes(row.occupied_bytes);
  const available = bytes(row.available_bytes), reserved = bytes(row.reserved_bytes);
  const denominator = BigInt(occupied) + BigInt(available);
  if (BigInt(total) !== denominator + BigInt(reserved) || denominator === 0n) {
    throw new Error("ADMIN_STORAGE_INVALID");
  }
  const bp = Number(BigInt(occupied) * 10000n / denominator);
  const level = bp >= 9000 ? "critical" : bp >= 8000 ? "warning" : "normal";
  if (row.usage_basis_points !== bp || row.level !== level) {
    throw new Error("ADMIN_STORAGE_INVALID");
  }
  return {source, observed_at: iso(row.observed_at), total_bytes: total,
    occupied_bytes: occupied, available_bytes: available, reserved_bytes: reserved,
    usage_basis_points: bp, level};
}

export function parseAdminStorageStatus(value: unknown): AdminStorageStatusResponse {
  const row = object(value);
  if (row.runtime_kind !== "render" && row.runtime_kind !== "non_render") {
    throw new Error("ADMIN_STORAGE_INVALID");
  }
  const render_application = volume(row.render_application, "render_application");
  const postgresql_storage = volume(row.postgresql_storage, "postgresql_volume");
  if ((row.runtime_kind === "render" && postgresql_storage !== null) ||
      (row.runtime_kind === "non_render" && render_application !== null)) {
    throw new Error("ADMIN_STORAGE_SOURCE_MISMATCH");
  }
  return {
    observed_at: iso(row.observed_at), runtime_kind: row.runtime_kind,
    database_bytes: row.database_bytes === null ? null : bytes(row.database_bytes),
    render_application, postgresql_storage,
  };
}
