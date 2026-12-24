import { QueryCache, QueryClient, type QueryKey } from "@tanstack/react-query";
import { activateUserCache, forgetUserDataOnLogout, startUserDataPersistence } from "./userDataCache";
import { bindWindowSettings, resetSettings, saveSettings } from "./settings";
import {resetWindowDrafts} from "./ownerDrafts";

import {
  hydratePublicCatalogQueries,
  startPublicCatalogPersistence,
} from "./publicCatalogPersistence";

// One shared request policy. These are freshness thresholds, not storage TTLs.
export const FAST_READ_MS = 60_000;
export const SLOW_READ_MS = 300_000;
export const VISUAL_ENERGY_READ_MS = 900_000;

function currentPageReadPathname(): string {
  const pathname = typeof window === "undefined" ? "/" : (window.location?.pathname ?? "/");
  // A direct visit on GitHub Pages includes the configured Next.js base path.
  const basePath = process.env.NEXT_PUBLIC_EFHC_BASE_PATH;
  if (basePath && (pathname === basePath || pathname.startsWith(basePath + "/"))) {
    return pathname.slice(basePath.length) || "/";
  }
  return pathname;
}

export function pageReadFreshnessMs(key: QueryKey, pathname = currentPageReadPathname()): number {
  const [scope, section, resource] = key;
  if (scope === "public-static" && section === "faq") return Infinity;
  if (scope === "browser-shop" && section === "intent-status") return 0;
  if (scope === "admin-linked") return 0;
  if (pathname === "/admin" || pathname.startsWith("/admin/")) return 0;
  if (["syncSnapshot", "accountBalance", "exchangePreview", "panels"].includes(String(scope))) {
    // Energy and Panels are display-only here; actual settlement pages keep their fast reads.
    if (pathname === "/" || /^\/panels(?:\/|$)/.test(pathname)) return VISUAL_ENERGY_READ_MS;
    return /^\/(panels|exchange|withdraw|shop|browser-shop|orders|balance|wallet|wallets)(\/|$)/.test(pathname) ? FAST_READ_MS : SLOW_READ_MS;
  }
  if (["wallets_me", "withdrawals", "withdrawal", "browser-shop", "shop-launcher"].includes(String(scope))) return FAST_READ_MS;
  if (scope === "profile" && (section === "unified-history" || ["balance-history", "withdraw-history", "exchange-history"].includes(String(resource)))) return FAST_READ_MS;
  return SLOW_READ_MS;
}

type ReadState = {
  queryKey: QueryKey;
  meta?: Record<string, unknown>;
  state: { status: string; dataUpdatedAt: number; errorUpdatedAt: number; isInvalidated: boolean; fetchStatus: string };
};

/** Ordinary reads may retry on a later entry, not on every failed interaction. */
export function isPageReadDue(query: ReadState, now = Date.now(), pathname?: string): boolean {
  const { state, queryKey } = query;
  if (state.fetchStatus !== "idle") return false;
  const interval = pageReadFreshnessMs(queryKey, pathname);
  // Explicit invalidation after a confirmed operation remains immediately usable.
  if (state.isInvalidated && (query.meta?.pageEntry || state.errorUpdatedAt <= state.dataUpdatedAt)) return true;
  const last = Math.max(state.dataUpdatedAt, state.errorUpdatedAt);
  return last === 0 || now - last >= interval;
}

// React Query bypasses refetchOnMount when a tab becomes enabled, changes
// key or has no data after a failure. Gate those entries by the same clock.
function canEnter(query: ReadState): boolean {
  return query.state.status !== "error" || isPageReadDue(query);
}

export function pageEntryOptions(enabled: boolean) {
  return { enabled: enabled && canEnter, retryOnMount: true, meta: { pageEntry: true } };
}

/** The app shell stays mounted between pages. Only a new route requests stale
 * active data. QueryObserver handles first mounts and newly enabled resources. */
export function refreshStalePageQueries(client: QueryClient, pathname?: string): Promise<void> {
  return client.refetchQueries({
    type: "active",
    predicate: query => {
      const [scope, section] = query.queryKey;
      if (scope === "auth" || (scope === "browser-shop" && section === "intent-status")) return false;
      return isPageReadDue(query, Date.now(), pathname);
    },
  }, { cancelRefetch: false });
}

// EFHC Mini App: a single global QueryClient.
export function createEfhcQueryClient() {
  const client = new QueryClient({
    queryCache: new QueryCache({
      onError: (_error, query) => {
        // React Query marks a failed fetch as invalidated. For entry reads,
        // reserve that flag for a subsequent explicit invalidateQueries call.
        // Keep the error, last successful data and both timestamps intact.
        if (query.meta?.pageEntry) query.setState({ isInvalidated: false });
      },
    }),
    defaultOptions: {
      queries: {
        staleTime: query => pageReadFreshnessMs(query.queryKey),
        gcTime: 86_400_000,
        networkMode: "always",
        retry: 0,
        retryOnMount: false,
        refetchOnMount: query => isPageReadDue(query),
        refetchOnWindowFocus: false,
        refetchOnReconnect: false,
        refetchInterval: false,
      },
      mutations: {
        retry: 0,
        // Never queue a backend action for automatic replay when connectivity returns.
        networkMode: "always",
      },
    },
  });
  if (typeof window !== "undefined") {
    // Hydrate only after React mount in the owner-bound query hooks; pre-hydrating
    // would mismatch the statically exported SSR tree on a cached reload.
    startUserDataPersistence(client);
  }
  return client;
}

/** Hydrate public catalog after React hydration: cached FAQ must not alter
 * the first client tree relative to the static SSR markup. */
export function restorePublicCatalogAfterMount(client: QueryClient): () => void {
  if (typeof window === "undefined") return () => undefined;
  hydratePublicCatalogQueries(client);
  return startPublicCatalogPersistence(client);
}

export function activateUserDataOwner(client: QueryClient, owner: string | null, admin: boolean): boolean {
  const changed = activateUserCache(client, owner, admin);
  if (changed) {
    resetWindowDrafts(owner!);
    // Privacy: never inherit another owner's settings after a Global ID switch.
    saveSettings(resetSettings());
    if (typeof window !== "undefined") window.dispatchEvent?.(new Event("efhc:user-owner-changed"));
  } else if (!admin && owner && bindWindowSettings()) {
    if (typeof window !== "undefined") window.dispatchEvent?.(new Event("efhc:user-settings-ready"));
  }
  return changed;
}

/** Revoke signed-out user display data without invalidating static PWA caches. */
export function forgetSignedOutUser(client: QueryClient): void {
  forgetUserDataOnLogout(client);
}
