import { pageEntryOptions } from "../lib/queryClient";
import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import {
  createBrowserShopAccessKey,
  createBrowserShopIntent,
  getBrowserShopBootstrap,
  getBrowserShopCatalog,
  getBrowserShopIntentStatus,
  getBrowserShopProfile,
  purchaseBrowserShopWithEfhc,
  type BrowserShopEfhcPurchaseRequest,
} from "../services/browserShop.service";
import { getAuthSessionRevision } from "../lib/auth-session";
import { queryKeys } from "./queryKeys";
import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import type { DbId } from "../types/db-id";

const TERMINAL = new Set([
  "CONFIRMED",
  "EXPIRED",
  "CANCELED",
  "FAILED",
]);

export function useBrowserShopAccessKey() {
  return useMutation({ mutationFn: createBrowserShopAccessKey });
}

export function useBrowserShopBootstrap(token: string) {
  return useQuery({
    queryKey: [...queryKeys.browserShop.bootstrap(token), useAuthOwnerGlobalId(), getAuthSessionRevision()],
    ...pageEntryOptions(Boolean(token)),
    queryFn: () => getBrowserShopBootstrap(token),
  });
}

export function useBrowserShopCatalog(enabled: boolean, token = "") {
  return useQuery({
    queryKey: queryKeys.browserShop.catalog,
    ...pageEntryOptions(enabled),
    queryFn: () => getBrowserShopCatalog(token),
  });
}

export function useBrowserShopProfile(token: string) {
  return useQuery({
    queryKey: [...queryKeys.browserShop.profile(token), useAuthOwnerGlobalId(), getAuthSessionRevision()],
    ...pageEntryOptions(Boolean(token)),
    queryFn: () => getBrowserShopProfile(token),
  });
}

export function useBrowserShopIntentStatus(
  token: string,
  intentId: DbId | null,
) {
  return useQuery({
    queryKey: queryKeys.browserShop.intentStatus(token, intentId),
    enabled: Boolean(token && intentId),
    queryFn: () => {
      if (!intentId) throw new Error("BROWSER_SHOP_INTENT_ID_REQUIRED");
      return getBrowserShopIntentStatus({ token, intentId });
    },
    // Active payment confirmation is a protected protocol, not an ordinary page read.
    staleTime: 0,
    retry: 1,
    retryOnMount: true,
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
    refetchOnReconnect: "always",
    refetchInterval: (query) => {
      const raw = String(query.state.data?.status || "").toUpperCase();
      return TERMINAL.has(raw) ? false : 5_000;
    },
    refetchIntervalInBackground: true,
  });
}

export function useBrowserShopCreateIntent(token: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: createBrowserShopIntent,
    onSuccess: async (result, request) => {
      // A selected VIP number was reserved by this confirmed intent creation.
      // Refresh inventory once, without extending the path to wallet signing.
      if (/^EFHC_VIP_NFT(?:_ANY)?_NUMBER_(?!0000)[0-9]{4}$/.test(request.sku)) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.browserShop.catalog }).catch(() => undefined);
      }
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: queryKeys.browserShop.bootstrap(token),
        }),
        queryClient.invalidateQueries({
          queryKey: queryKeys.browserShop.profile(token),
        }),
        queryClient.invalidateQueries({
          queryKey: queryKeys.browserShop.intentStatus(
            token,
            result.intent_id,
          ),
        }),
      ]);
    },
  });
}

function purchaseKey(token: string, owner: string | null) {
  return ["browser-shop", "purchase-efhc", token, owner, getAuthSessionRevision()] as const;
}

// Orders can mount after a failed confirming profile GET. Use the existing
// mutation result to reconcile that order without submitting another purchase.
export function useLatestShopPurchase(token: string, needed: boolean) {
  const client = useQueryClient();
  const owner = useAuthOwnerGlobalId();
  if (!needed || !owner || !token) return;
  return client.getMutationCache().findAll({
    mutationKey: purchaseKey(token, owner), exact: true, status: "success",
  }).at(-1)?.state.data;
}

export function useBrowserShopEfhcPurchase(token: string) {
  const queryClient = useQueryClient();
  const globalId = useAuthOwnerGlobalId();
  return useMutation({
    mutationKey: purchaseKey(token, globalId),
    mutationFn: (request: BrowserShopEfhcPurchaseRequest) => purchaseBrowserShopWithEfhc(request, token),
    onSuccess: async () => {
      // Payment has already committed. A read failure cannot reverse it or
      // cause the UI to submit a second charge for the same purchase.
      await Promise.allSettled([
        queryClient.invalidateQueries({ queryKey: ["browser-shop"] }),
        ...(globalId ? [
          queryClient.invalidateQueries({
            queryKey: queryKeys.account.current(globalId),
            refetchType: "active",
          }),
          queryClient.invalidateQueries({
            queryKey: queryKeys.snapshot.current(globalId),
            refetchType: "active",
          }),
        ] : []),
      ]);
    },
  });
}
