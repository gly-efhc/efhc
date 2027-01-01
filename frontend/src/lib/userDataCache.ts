import type { QueryClient, QueryKey } from "@tanstack/react-query";
import { syncSnapshotSchema } from "../services/snapshot.service";
import { balanceHistoryItemSchema, profilePhotoSourcesSchema } from "../services/profile.service";
import { referralsPageSchema } from "../services/referrals.service";
import { selectMyTasks } from "../services/tasks.service";
import { myPlusTopSchema, topPageSchema } from "../services/ranks.service";
import { PanelsPageResponseSchema, WithdrawPageResponseSchema } from "./api/generated/economicUserSeamValidators";
import { windowStateStorage } from "./windowState";
import { clearTelegramDeviceCache, readTelegramDeviceCache, writeTelegramDeviceCache } from "./telegramDeviceCache";
import { restoreTelegramDisplayOwner } from "./displayOwner";

const KEY = "EFHC_USER_DATA_CACHE_V1";
const MAX_BYTES = 3_000_000;
// Owner-scoped display snapshots have no calendar TTL; Serwist manages
// only public HTTP resources, not private validated local display snapshots.
// Only display data. Never persist credentials, handoff tokens, permissions or mutations.
const RESOURCES = new Set(["syncSnapshot", "panels", "referrals", "ranks", "exchangePreview", "tasksMy", "tasksEarnings", "profile", "withdrawals"]);
type Entry = {key: QueryKey; data: unknown; updatedAt: number};
type Cache = {owner: string | null; entries: Entry[]};
const controllers = new WeakMap<QueryClient, Cache>();
let settingsOwner: string | null = null;
const validId = (value: unknown): value is string => typeof value === "string" && /^\d{10}$/.test(value) && value !== "0000000000";
const userKey = (key: QueryKey) => RESOURCES.has(String(key[0])) && validId(key[1]);

// These private views live in QueryClient only. Keep them out of disk snapshots
// and discard them on the same owner boundaries as persisted display data.
function memoryDisplayFor(key: QueryKey, owner: string | null): boolean {
  const [scope, section] = key;
  if (scope === "wallets_me" || scope === "accountBalance") return section === owner;
  if (scope === "profile" && section === "unified-history") return key[2] === owner;
  if (scope === "skins" && (section === "mine" || section === "switcher")) return key[2] === owner;
  if (scope === "shop-launcher" && section === "truth") return key[2] === owner;
  return scope === "browser-shop" && (section === "bootstrap" || section === "profile") && key[3] === owner;
}

type DisplaySchema = {
  safeParse(value: unknown): {success: true; data: unknown} | {success: false};
};

function normalizeDisplayPages(data: unknown, schema: DisplaySchema): unknown | null {
  if (!data || typeof data !== "object") return null;
  const {pages, pageParams} = data as {pages?: unknown; pageParams?: unknown};
  if (!Array.isArray(pages) || !Array.isArray(pageParams) || !pages.length ||
      pages.length !== pageParams.length ||
      !pageParams.every(value => value === null || (typeof value === "string" && value.length > 0))) return null;
  const parsedPages = [];
  for (const page of pages) {
    const parsed = schema.safeParse(page);
    if (!parsed.success) return null;
    parsedPages.push(parsed.data);
  }
  return {pages: parsedPages, pageParams};
}

/** Reuse the actual API display schemas for the proven unsafe restored shapes. */
function normalizeDisplayEntry(entry: Entry): Entry | null {
  if (!Array.isArray(entry?.key)) return null;
  const [resource, owner, section] = entry.key;
  if (resource === "ranks") {
    if (entry.key.length !== 3) return null;
    if (section === "my-plus-top") {
      const parsed = myPlusTopSchema.safeParse(entry.data);
      return parsed.success && parsed.data.me.global_id === owner
        ? {...entry, data: parsed.data} : null;
    }
    if (section !== "top") return null;
    const data = normalizeDisplayPages(entry.data, topPageSchema);
    return data ? {...entry, data} : null;
  }
  if ((resource === "panels" || resource === "referrals") && section === "list") {
    const data = normalizeDisplayPages(
      entry.data, resource === "panels" ? PanelsPageResponseSchema : referralsPageSchema,
    );
    return data ? {...entry, data} : null;
  }
  if (resource === "profile" && section === "photo-sources") {
    const parsed = profilePhotoSourcesSchema.safeParse(entry.data);
    return parsed.success ? {...entry, data: parsed.data} : null;
  }
  if (resource === "tasksMy") {
    try { return withoutTransientTaskGrants({...entry, data: selectMyTasks(entry.data)}); }
    catch { return null; }
  }
  return entry;
}

/** Only restore confirmed withdrawal reads in the format consumed by their query hooks. */
function restorableEntry(entry: Entry): boolean {
  if (!Array.isArray(entry?.key) || !userKey(entry.key)) return false;
  if (entry.key[0] !== "withdrawals") return true;
  if (entry.key[2] === "balance-history") return balanceHistoryItemSchema.array().safeParse(entry.data).success;
  if (entry.key[2] !== "list" || !entry.data || typeof entry.data !== "object") return false;
  const pages = (entry.data as {pages?: unknown}).pages;
  const pageParams = (entry.data as {pageParams?: unknown}).pageParams;
  return Array.isArray(pages) && Array.isArray(pageParams) &&
    pages.length > 0 && pages.length === pageParams.length &&
    pages.every(page => WithdrawPageResponseSchema.safeParse(page).success);
}
// Website redirect grants are transient native-session capabilities, not display data.
// Preserve task status/advertising counters but never put a visit grant on disk.
function withoutTransientTaskGrants(entry: Entry): Entry {
  if (entry.key[0] !== "tasksMy" || !Array.isArray(entry.data)) return entry;
  return {...entry, data: entry.data.map(item => {
    if (!item || typeof item !== "object" || !item.progress ||
        typeof item.progress !== "object" || !("website_visit" in item.progress)) return item;
    const progress = {...item.progress};
    delete progress.website_visit;
    return {...item, progress};
  })};
}
const emptyCache = (): Cache => ({owner: null, entries: []});

function decode(raw: string | null): Cache {
  try {
    const value = JSON.parse(raw || "null");
    if (validId(value?.owner) && Array.isArray(value.entries)) {
      // Historical records may contain lastHumanVisitAt. Ignore that field:
      // age-based eviction of personal data was explicitly withdrawn.
      return {
      owner: value.owner,
      entries: value.entries.map((e: Entry) => normalizeDisplayEntry(e))
        .filter((e: Entry | null): e is Entry => e !== null && restorableEntry(e) && e.key[1] === value.owner && e.data !== undefined && Number.isFinite(e.updatedAt))
        .filter((e: Entry) => e.key[0] !== "syncSnapshot" || (syncSnapshotSchema.safeParse(e.data).success && (e.data as {profile: {global_id: string}}).profile.global_id === value.owner)),
      };
    }
  } catch { /* Storage is optional; it never gates rendering. */ }
  return emptyCache();
}
function read(): Cache {
  const storage = windowStateStorage();
  const raw = storage.getItem(KEY);
  const cache = decode(raw);
  if (raw && !cache.owner) storage.removeItem(KEY);
  return cache;
}
function durable(owner: string): Cache {
  try {
    const key = `${KEY}:${owner}`;
    const raw = window.localStorage.getItem(key);
    const cache = decode(raw);
    if (cache.owner === owner) return cache;
    if (raw) window.localStorage.removeItem(key);
  } catch { /* Optional device persistence may be unavailable. */ }
  return {owner, entries: []};
}
function persist(cache: Cache, publish = true) {
  try {
    const entries: Entry[] = [];
    // Energy is the warm-start anchor even if other read pages fill the budget.
    const order = [...cache.entries.filter(entry => entry.key[0] === "syncSnapshot"),
      ...cache.entries.filter(entry => entry.key[0] !== "syncSnapshot")];
    for (const entry of order) {
      if (new Blob([JSON.stringify([...entries, entry])]).size <= MAX_BYTES) entries.push(entry);
    }
    const raw = JSON.stringify({owner: cache.owner, entries});
    // A WebView can permit reads but reject one storage write. The native
    // Telegram path must still receive the same validated envelope.
    try { windowStateStorage().setItem(KEY, raw); } catch { /* optional */ }
    if (publish && cache.owner && entries.length) {
      try { window.localStorage.setItem(`${KEY}:${cache.owner}`, raw); } catch { /* optional */ }
      writeTelegramDeviceCache(cache.owner, raw);
    }
  } catch { /* Keep the current in-memory model if disk storage is unavailable. */ }
}
/** Cold Mini App launch: rehydrate the same existing read cache, not an auth
 * session. Never overwrite a current foreign owner or fresher confirmed read. */
export async function restoreTelegramDeviceCache(client: QueryClient): Promise<void> {
  const current = controllers.get(client);
  if (!current) return;
  const raw = await readTelegramDeviceCache();
  if (!raw) return;
  const restored = decode(raw);
  const owner = restored.owner;
  if (!owner || !restored.entries.length || (current.owner && current.owner !== owner) ||
      !restoreTelegramDisplayOwner(owner)) return;
  const merged = new Map<string, Entry>();
  for (const entry of [...restored.entries, ...durable(owner).entries, ...current.entries]) {
    if (entry.key[1] !== owner) continue;
    const key = JSON.stringify(entry.key);
    const old = merged.get(key);
    if (!old || entry.updatedAt >= old.updatedAt) merged.set(key, entry);
  }
  current.owner = owner;
  current.entries = [...merged.values()].sort((a,b)=>b.updatedAt-a.updatedAt);
  activateUserCache(client, owner, false);
}
export function currentUserDataOwner(): string | null {
  return settingsOwner ?? (typeof window === "undefined" ? null : read().owner);
}

export function startUserDataPersistence(client: QueryClient) {
  const cache = read();
  controllers.set(client, cache);
  client.getQueryCache().subscribe(event => {
    if (event.type !== "updated" || event.action.type !== "success") return;
    const query = event.query;
    if (!query || !userKey(query.queryKey) || query.queryKey[1] !== cache.owner) return;
    // A rejected refetch still contains the last confirmed data.
    if (query.state.data === undefined) return;
    const entry = normalizeDisplayEntry({key: query.queryKey, data: query.state.data, updatedAt: query.state.dataUpdatedAt});
    if (!entry || !restorableEntry(entry)) return;
    const key = JSON.stringify(query.queryKey);
    cache.entries = [entry, ...cache.entries.filter(e => JSON.stringify(e.key) !== key)];
    persist(cache);
  });
}
export function activateUserCache(client: QueryClient, owner: string | null, admin: boolean): boolean {
  if (admin || !validId(owner)) return false;
  const cache = controllers.get(client);
  if (!cache) return false;
  const changed = cache.owner !== null && cache.owner !== owner;
  if (changed) {
    // OWNER invariant: a Global ID switch invalidates prior display data.
    // Returning to a previous owner requires a new authoritative read.
    const previousOwner = cache.owner;
    cache.entries = [];
    cache.owner = owner;
    settingsOwner = owner;
    persist(cache, false);
    // Removing cancels the old queries, including their fetch AbortSignal.
    client.removeQueries({predicate: q => userKey(q.queryKey) || memoryDisplayFor(q.queryKey, previousOwner)});
  } else {
    // A recovered tab may retain its verified owner marker while its
    // session entry list is empty. Restore the same owner's durable snapshot.
    if (cache.owner === null || (cache.owner === owner && cache.entries.length === 0)) {
      const restored = durable(owner);
      cache.entries = restored.entries;
    }
    cache.owner = owner;
    settingsOwner = owner;
  }
  // Hydrate after removing any foreign-owner queries and before first paint.
  for (const entry of [...cache.entries]) {
    if (client.getQueryData(entry.key) === undefined) client.setQueryData(entry.key, entry.data, {updatedAt: entry.updatedAt});
  }
  persist(cache, !changed);
  return changed;
}

/** An explicit sign-out revokes personal display snapshots. Normal browser
 * reopening does not call this, preserving same-owner offline warm starts. */
export function forgetUserDataOnLogout(client: QueryClient): void {
  const cache = controllers.get(client);
  if (!cache) return;
  const owner = cache.owner;
  cache.owner = null;
  cache.entries = [];
  settingsOwner = null;
  windowStateStorage().removeItem(KEY);
  if (owner) {
    try { window.localStorage.removeItem(`${KEY}:${owner}`); }
    catch { /* Optional storage may be unavailable. */ }
  }
  client.removeQueries({predicate: query => userKey(query.queryKey) || memoryDisplayFor(query.queryKey, owner)});
}

/** Replace the rank pagination snapshot after a successful explicit refresh.
 * The freshly confirmed summary and all unrelated owner/settings data remain.
 */
export function discardRankTopSnapshot(client: QueryClient, owner: string): void {
  const cache = controllers.get(client);
  if (cache?.owner === owner) {
    cache.entries = cache.entries.filter(entry =>
      !(entry.key[0] === "ranks" && entry.key[1] === owner && entry.key[2] === "top"));
    persist(cache);
    if (!cache.entries.length && typeof window !== "undefined") {
      try { window.localStorage.removeItem(`${KEY}:${owner}`); } catch { /* Storage is optional. */ }
    }
  }
  client.removeQueries({queryKey: ["ranks", owner, "top"], exact: true});
}

/** Clear display data without ending the current owner or changing settings. */
export function clearUserDisplaySnapshots(client: QueryClient): Promise<void> {
  const cache = controllers.get(client);
  const owner = cache?.owner ?? currentUserDataOwner();
  if (!owner) return Promise.resolve();
  const filters = {predicate: (query: {queryKey: QueryKey}) =>
    (userKey(query.queryKey) && query.queryKey[1] === owner) || memoryDisplayFor(query.queryKey, owner)};
  const nativeClear = clearTelegramDeviceCache(owner);
  const canceled = client.cancelQueries(filters, {silent: true, revert: false});
  if (cache?.owner === owner) cache.entries = [];
  client.removeQueries(filters);
  windowStateStorage().setItem(KEY, JSON.stringify({owner, entries: []}));
  if (typeof window !== "undefined") window.localStorage.removeItem(`${KEY}:${owner}`);
  return Promise.all([canceled, nativeClear]).then(() => undefined);
}
