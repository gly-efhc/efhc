import { isGlobalId, type GlobalId } from "../types/identity";

// Device-local navigation IDs only. The caller requires a current live
// Admin grant before reading/writing; this key is never an access proof.
const PREFIX = "efhc:admin:users:recent-global-ids:";
type RecentStorage = Pick<Storage, "getItem" | "setItem">;

export function adminRecentUsersKey(owner: GlobalId): string {
  return PREFIX + owner;
}

/** Navigation preference only; not an authorization proof or copied profile data. */
export function isAdminRecentUsersStorageKey(key: string): boolean {
  return key.startsWith(PREFIX) && isGlobalId(key.slice(PREFIX.length));
}

function uniqueRecentIds(values: unknown): GlobalId[] {
  if (!Array.isArray(values)) return [];
  return [...new Set(values.filter(isGlobalId))].slice(0, 3);
}

function deviceStorage(): RecentStorage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function readRecentAdminUsers(
  owner: GlobalId,
  storage: RecentStorage | null = deviceStorage(),
): GlobalId[] {
  if (!isGlobalId(owner)) return [];
  try {
    return uniqueRecentIds(JSON.parse(storage?.getItem(adminRecentUsersKey(owner)) || "[]"));
  } catch {
    return [];
  }
}

export function rememberRecentAdminUser(
  owner: GlobalId,
  id: GlobalId,
  fallback: readonly GlobalId[] = [],
  storage: RecentStorage | null = deviceStorage(),
): GlobalId[] {
  if (!isGlobalId(owner) || !isGlobalId(id)) return [];
  let current = uniqueRecentIds(fallback);
  const key = adminRecentUsersKey(owner);
  // Read the latest list when another tab may have changed the same owner’s
  // history. With unavailable storage the active component retains its list.
  try {
    const raw = storage?.getItem(key);
    if (raw !== undefined && raw !== null) current = uniqueRecentIds(JSON.parse(raw));
  } catch { /* Best-effort navigation preference, never fail a user lookup. */ }
  const next = uniqueRecentIds([id, ...current]);
  try {
    storage?.setItem(key, JSON.stringify(next));
  } catch { /* Device storage may be disabled. */ }
  return next;
}
