import type { QueryClient, QueryKey } from "@tanstack/react-query";
import releaseAssets from "../../release-assets-manifest.json" with { type: "json" };

const STORAGE_KEY = "efhc_public_catalog_queries_v1";
const MAX_BYTES = 3_000_000;
const SAFE_PREFIX = "public-static";

type StoredEntry = {
  data: unknown;
  key: QueryKey;
  updatedAt: number;
  assetRevision?: string;
};

function faqAssetRevision(key: QueryKey): string | undefined {
  if (key[0] !== SAFE_PREFIX || key[1] !== "faq" || typeof key[2] !== "string") return undefined;
  const files: Record<string, string> = releaseAssets.files;
  return files[`public/faq/${key[2]}.json`];
}

function matchesCurrentAsset(entry: StoredEntry): boolean {
  if (entry.key[0] !== SAFE_PREFIX || entry.key[1] !== "faq") return true;
  const revision = faqAssetRevision(entry.key);
  return Boolean(revision && entry.assetRevision === revision);
}

function isSafeKey(key: QueryKey): boolean {
  return Array.isArray(key) && (
    key[0] === SAFE_PREFIX ||
    (key.length === 1 && key[0] === "tasksCatalog") ||
    (key.length === 2 && key[0] === "browser-shop" && key[1] === "catalog")
  );
}

function readEntries(): StoredEntry[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY) || "[]";
    const value = JSON.parse(raw) as unknown;
    if (!Array.isArray(value)) return [];
    return value.filter((entry): entry is StoredEntry => {
      if (!entry || typeof entry !== "object") return false;
      const item = entry as StoredEntry;
      return (
        isSafeKey(item.key) &&
        Number.isFinite(item.updatedAt) &&
        matchesCurrentAsset(item)
      );
    });
  } catch {
    return [];
  }
}

function writeEntries(entries: StoredEntry[]): void {
  if (typeof window === "undefined") return;
  try {
    const sorted = [...entries].sort(
      (left, right) => right.updatedAt - left.updatedAt,
    );
    let selected: StoredEntry[] = [];
    for (const entry of sorted) {
      const candidate = [...selected, entry];
      const text = JSON.stringify(candidate);
      if (new Blob([text]).size > MAX_BYTES) break;
      selected = candidate;
    }
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify(selected),
    );
  } catch {
    // Public catalogue persistence is best effort only.
  }
}

export function hydratePublicCatalogQueries(
  client: QueryClient,
): void {
  for (const entry of readEntries()) {
    // Hydration is an offline fallback, never a second source allowed to
    // replace a response that already reached the current QueryClient.
    if (client.getQueryData(entry.key) !== undefined) continue;
    client.setQueryData(entry.key, entry.data, {
      updatedAt: entry.updatedAt,
    });
  }
}

export function startPublicCatalogPersistence(
  client: QueryClient,
): () => void {
  if (typeof window === "undefined") return () => undefined;
  let queued = false;
  const flush = () => {
    queued = false;
    const entries = client
      .getQueryCache()
      .getAll()
      .filter((query) => isSafeKey(query.queryKey))
      .filter((query) => query.state.status === "success")
      .map((query) => ({
        key: query.queryKey,
        data: query.state.data,
        updatedAt: query.state.dataUpdatedAt || Date.now(),
        assetRevision: faqAssetRevision(query.queryKey),
      }));
    if (entries.length > 0 || readEntries().length > 0) writeEntries(entries);
  };
  return client.getQueryCache().subscribe((event) => {
    if (!event?.query || !isSafeKey(event.query.queryKey)) return;
    if (queued) return;
    queued = true;
    window.setTimeout(flush, 120);
  });
}

/** Remove the public fallback without touching any other local storage. */
export function clearPublicCatalogSnapshots(client: QueryClient): Promise<void> {
  const filters = {predicate: (query: {queryKey: QueryKey}) => isSafeKey(query.queryKey)};
  const canceled = client.cancelQueries(filters, {silent: true, revert: false});
  client.removeQueries(filters);
  if (typeof window !== "undefined") window.localStorage.removeItem(STORAGE_KEY);
  return canceled;
}
