import type { AdminStorageGrowth, AdminStorageQuota, AdminStorageStatusResponse, AdminStorageVolume } from "./api/generated/adminSeams";

const MAX_BYTES = 9223372036854775807n;
function invalid(): never { throw new Error("ADMIN_STORAGE_INVALID"); }
function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return invalid();
  return value as Record<string, unknown>;
}
function bytes(value: unknown, signed = false): string {
  const pattern = signed ? /^(0|-?[1-9][0-9]{0,18})$/ : /^(0|[1-9][0-9]{0,18})$/;
  if (typeof value !== "string" || !pattern.test(value)) return invalid();
  const amount = BigInt(value);
  if (amount > MAX_BYTES || amount < -MAX_BYTES) return invalid();
  return value;
}
function iso(value: unknown): string {
  if (typeof value !== "string" || !/(?:Z|\+00:00)$/.test(value)
      || !Number.isFinite(Date.parse(value))) return invalid();
  return value;
}
function volume(value: unknown, source: AdminStorageVolume["source"]): AdminStorageVolume | null {
  if (value === null) return null;
  const row = object(value);
  if (row.source !== source) return invalid();
  const total = bytes(row.total_bytes), occupied = bytes(row.occupied_bytes);
  const available = bytes(row.available_bytes), reserved = bytes(row.reserved_bytes);
  const usable = BigInt(occupied) + BigInt(available);
  if (BigInt(total) !== usable + BigInt(reserved) || usable === 0n) return invalid();
  return {source, observed_at: iso(row.observed_at), total_bytes: total,
    occupied_bytes: occupied, available_bytes: available, reserved_bytes: reserved};
}
function quota(value: unknown): AdminStorageQuota | null {
  if (value === null) return null;
  const row = object(value);
  if (row.source !== "neon_branch_quota") return invalid();
  const limit = bytes(row.limit_bytes), logical = bytes(row.logical_size_bytes), available = bytes(row.available_bytes);
  const remainder = BigInt(limit) - BigInt(logical);
  if (BigInt(limit) === 0n || BigInt(available) !== (remainder > 0n ? remainder : 0n)) return invalid();
  return {source:"neon_branch_quota",observed_at:iso(row.observed_at),
    limit_bytes:limit,logical_size_bytes:logical,available_bytes:available};
}
function growth(value: unknown, target: number, observedAt: string,
  databaseBytes: string | null): AdminStorageGrowth | null {
  if (value === null) return null;
  if (databaseBytes === null) return invalid();
  const row = object(value), delta = bytes(row.delta_bytes, true);
  const from = iso(row.from_observed_at), to = iso(row.to_observed_at);
  const seconds = row.elapsed_seconds;
  // Date.parse retains milliseconds; the server retains microseconds.
  const measured = (Date.parse(to) - Date.parse(from)) / 1000;
  if (typeof seconds !== "number" || !Number.isSafeInteger(seconds) || seconds <= 0
      || Math.abs(seconds - target) > 3600 || Math.abs(seconds - measured) > 1
      || Date.parse(to) !== Date.parse(observedAt) || Date.parse(from) >= Date.parse(to)
      || BigInt(delta) > BigInt(databaseBytes) || BigInt(databaseBytes) - BigInt(delta) > MAX_BYTES) return invalid();
  return {delta_bytes: delta, from_observed_at: from, to_observed_at: to, elapsed_seconds: seconds};
}

function forecast(size: bigint, capacity: bigint, trend: AdminStorageGrowth | null, threshold: bigint): number | null {
  if (!trend || BigInt(trend.delta_bytes) <= 0n) return null;
  const gap = threshold * capacity - 100n * size;
  if (gap <= 0n) return 0;
  const numerator = gap * BigInt(trend.elapsed_seconds);
  const denominator = 100n * BigInt(trend.delta_bytes) * 86400n;
  const days = (numerator + denominator - 1n) / denominator;
  return days <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(days) : null;
}

/** All byte values are exact decimal strings; nullable means unobserved,
 * never zero. Pressure uses only a proven database volume or authorized TEST quota. */
export function parseAdminStorageStatus(value: unknown): AdminStorageStatusResponse {
  const row = object(value), observed_at = iso(row.observed_at);
  const relation = row.database_storage_relation;
  if (relation !== "local" && relation !== "external" && relation !== "unknown") return invalid();
  const database_bytes = row.database_bytes === null ? null : bytes(row.database_bytes);
  const application_storage = volume(row.application_storage, "application_filesystem");
  const postgresql_storage = volume(row.postgresql_storage, "postgresql_volume");
  const database_quota = quota(row.database_quota);
  if ((relation === "local") !== Boolean(postgresql_storage) ||
      (relation === "external") !== Boolean(database_quota)) return invalid();
  if (database_quota) {
    const ageMs = Date.parse(observed_at) - Date.parse(database_quota.observed_at);
    if (ageMs < 0 || ageMs > 65 * 60 * 1000) return invalid();
  }

  const growth_24h = growth(row.growth_24h, 86400, observed_at, database_bytes);
  const growth_7d = growth(row.growth_7d, 604800, observed_at, database_bytes);
  const growth_30d = growth(row.growth_30d, 2592000, observed_at, database_bytes);
  const trend = growth_30d ?? growth_7d ?? growth_24h;
  const average_daily_growth_bytes = trend
    ? String(BigInt(trend.delta_bytes) * 86400n / BigInt(trend.elapsed_seconds)) : null;
  if (row.average_daily_growth_bytes !== average_daily_growth_bytes) return invalid();

  const db = database_bytes === null ? null : BigInt(database_bytes);
  const candidate = postgresql_storage
    ? {source:"postgresql_volume" as const, occupied:postgresql_storage.occupied_bytes, available:postgresql_storage.available_bytes}
    : database_quota
      ? {source:"neon_branch_quota" as const, occupied:database_quota.logical_size_bytes, available:database_quota.available_bytes}
      : null;
  const potential = db !== null && candidate && db <= BigInt(candidate.occupied)
    ? db + BigInt(candidate.available) : null;
  const capacity = potential !== null && potential > 0n && potential <= MAX_BYTES ? potential : null;
  const database_capacity_source = capacity === null ? null : candidate?.source ?? null;
  const database_capacity_bytes = capacity === null ? null : String(capacity);
  const database_usage_basis_points = capacity !== null && db !== null
    ? Number(db * 10000n / capacity) : null;
  const bp = database_usage_basis_points;
  const database_level = bp === null ? null : bp >= 9000 ? "critical" : bp >= 8000 ? "warning" : "normal";
  const forecast_to_80_days = db !== null && capacity !== null ? forecast(db,capacity,trend,80n) : null;
  const forecast_to_90_days = db !== null && capacity !== null ? forecast(db,capacity,trend,90n) : null;
  if (row.database_capacity_source !== database_capacity_source || row.database_capacity_bytes !== database_capacity_bytes || row.database_usage_basis_points !== bp
      || row.database_level !== database_level || row.forecast_to_80_days !== forecast_to_80_days
      || row.forecast_to_90_days !== forecast_to_90_days) return invalid();
  return {observed_at, database_storage_relation: relation, database_bytes, application_storage,
    postgresql_storage, database_quota, database_capacity_source, database_capacity_bytes, database_usage_basis_points, database_level,
    growth_24h, growth_7d, growth_30d, average_daily_growth_bytes, forecast_to_80_days, forecast_to_90_days};
}

/** Presentation only; retain the exact byte string in the caller's title. */
export function formatStorageBytes(value: string, signed = false): string {
  const amount = BigInt(value);
  const magnitude = amount < 0n ? -amount : amount;
  const prefix = amount < 0n ? "−" : signed && amount > 0n ? "+" : "";
  const units = [[1024n ** 4n,"TiB"], [1024n ** 3n,"GiB"], [1024n ** 2n,"MiB"], [1024n,"KiB"]] as const;
  for (const [unit, name] of units) {
    if (magnitude >= unit) {
      const tenths = magnitude * 10n / unit;
      return `${prefix}${tenths / 10n}.${tenths % 10n} ${name}`;
    }
  }
  return `${prefix}${magnitude} B`;
}
