/** Owner-scoped UTC daily-limit display cache. No rewards or advertisement media. */
const PREFIX = "efhc.tasks.ad-limits";
const VALID_OWNER = /^\d{10}$/;
type DailyLimitEntry = { codes: Set<string>; limits: Record<string, number> };
type FreshAdProgress = { code: string; limit: number; remaining: number };
export function utcAdDay(nowMs = Date.now()): string {
  return new Date(nowMs).toISOString().slice(0, 10);
}
function storageKey(owner: string | null): string | null {
  return owner && VALID_OWNER.test(owner) && owner !== "0000000000" ? `${PREFIX}:${owner}` : null;
}
function validLimit(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 1 && value <= 100;
}
function readEntry(owner: string | null, nowMs: number): DailyLimitEntry {
  const key = storageKey(owner);
  const empty = { codes: new Set<string>(), limits: {} };
  if (!key || typeof window === "undefined") return empty;
  try {
    const raw = JSON.parse(window.localStorage.getItem(key) || "null");
    if (raw?.utcDay === utcAdDay(nowMs) && Array.isArray(raw.codes)) {
      const codes: Set<string> = new Set(raw.codes.filter((code: unknown): code is string =>
        typeof code === "string" && code.length > 0 && code.length <= 128));
      const limits = Object.fromEntries([...codes].flatMap(code => {
        const limit = raw.limits?.[code];
        return validLimit(limit) ? [[code, limit]] : [];
      }));
      return { codes, limits };
    }
  } catch { /* Corrupt optional display data never grants a reward. */ }
  return empty;
}
export function readAdDailyLimits(owner: string | null, nowMs = Date.now()): Set<string> {
  return readEntry(owner, nowMs).codes;
}
export function writeAdDailyLimits(
  owner: string | null,
  codes: ReadonlySet<string>,
  nowMs = Date.now(),
  observedLimits: Readonly<Record<string, number>> = {},
): void {
  const key = storageKey(owner);
  if (!key || typeof window === "undefined") return;
  try {
    const previous = readEntry(owner, nowMs);
    const safeCodes = [...codes].filter(code => code.length > 0 && code.length <= 128).slice(0, 200);
    const limits = Object.fromEntries(safeCodes.flatMap(code => {
      const limit = observedLimits[code] ?? previous.limits[code];
      return validLimit(limit) ? [[code, limit]] : [];
    }));
    window.localStorage.setItem(key, JSON.stringify({
      utcDay: utcAdDay(nowMs),
      codes: safeCodes,
      limits,
    }));
  } catch { /* Server remains authoritative for daily reward availability. */ }
}

/** Only use fresh, owner-scoped server progress, never cached/unconfirmed responses.
 * Old display-only markers have no cap snapshot; a confirmed remaining quota
 * supersedes them. New markers remain blocked until the configured cap grows.
 */
export function reconcileAdDailyLimits(
  owner: string | null,
  freshProgress: readonly FreshAdProgress[],
  nowMs = Date.now(),
): Set<string> | null {
  const { codes, limits } = readEntry(owner, nowMs);
  let changed = false;
  for (const { code, limit, remaining } of freshProgress) {
    if (!codes.has(code) || !validLimit(limit) ||
        !Number.isSafeInteger(remaining) || remaining < 1 || remaining > limit) continue;
    const blockedAt = limits[code];
    if (validLimit(blockedAt) && limit <= blockedAt) continue;
    codes.delete(code);
    changed = true;
  }
  if (!changed) return null;
  writeAdDailyLimits(owner, codes, nowMs);
  return codes;
}
