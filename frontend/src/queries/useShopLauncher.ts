import { useEffect, useRef, useState } from "react";
import type { Lang } from "../lib/i18n";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { usePortugueseLocale } from "../hooks/usePortugueseLocale";
import { appendShopPresentationLocale } from "../lib/portal/shopPresentationLocale";

import {
  createPreparedShopLauncher,
  openShopExternal,
  openVipNftExternal,
  type ShopLauncherResult,
} from "../lib/portal/shopLauncher";
import { createBrowserShopAccessKey } from "../services/browserShop.service";
import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../lib/auth-session";
import { useAuthState } from "../hooks/auth/useAuthState";
import { isDemoGuestSession } from "../demo/session";
import { getShopLauncherTruth } from "../services/shopLauncher.service";

export function useShopLauncherTruth() {
  return useQuery({
    queryKey: ["shop-launcher", "truth", useAuthOwnerGlobalId(), getAuthSessionRevision()],
    queryFn: () => getShopLauncherTruth(),
  });
}

export function useShopLauncher(lang: Lang) {
  const queryClient = useQueryClient();
  const portugueseLocale = usePortugueseLocale();

  return useMutation<ShopLauncherResult, Error, void>({
    mutationFn: async () => {
      // Canon: the in-app Shop control is only a signed launcher.
      // Product/catalog UI belongs exclusively to the separate browser document
      // served from the same VPS at canonical /browser-shop.
      const access = await createBrowserShopAccessKey();
      openShopExternal(appendShopPresentationLocale(access.redirect_url, lang === "pt" ? portugueseLocale ?? "pt-PT" : lang));
      return "browser_shop_opened";
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: ["browser-shop"],
      });
    },
  });
}


/** HUB-only: prepare an ephemeral grant once on entry, never open automatically. */
export function useHubShopLauncher(lang: Lang, enabled: boolean) {
  const fallback = useShopLauncher(lang);
  const queryClient = useQueryClient();
  const portugueseLocale = usePortugueseLocale();
  const auth = useAuthState();
  const revision = getAuthSessionRevision();
  const scope = enabled && auth.authenticated && auth.globalId && !isDemoGuestSession()
    ? `${auth.globalId}:${revision}` : null;
  const current = useRef({scope, revision});
  current.current = {scope, revision};
  const mounted = useRef(false);
  const getScope = () => mounted.current && current.current.scope
    && current.current.revision === getAuthSessionRevision()
    && getAuthAuthorizationHeader() ? current.current.scope : null;
  const [launcher] = useState(() => createPreparedShopLauncher({
    issue: createBrowserShopAccessKey, scope: getScope,
  }));
  const clickPending = useRef(false);
  const [isPending, setPending] = useState(false);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    // A changed identity or disabled link also revokes the in-memory key.
    // StrictMode and a click during preparation share the same single flight.
    void launcher.prepare().catch(() => { /* A deliberate tap may retry. */ });
  }, [launcher, scope]);

  async function mutateAsync() {
    if (clickPending.current) return;
    clickPending.current = true;
    setPending(true);
    try {
      if (!getScope()) {
        // Preserve the original explicit-tap behavior for non-native sessions.
        await fallback.mutateAsync();
        return;
      }
      const telegram = typeof (globalThis as any)?.Telegram?.WebApp?.openLink === "function";
      const opened = await launcher.launch(url => {
        openShopExternal(appendShopPresentationLocale(url, lang === "pt" ? portugueseLocale ?? "pt-PT" : lang));
      }, telegram);
      if (opened) {
        await queryClient.invalidateQueries({queryKey: ["browser-shop"]});
      }
    } finally {
      clickPending.current = false;
      if (mounted.current) setPending(false);
    }
  }

  return { mutateAsync, isPending: isPending || fallback.isPending };
}

export function useVipNftLauncher() {
  return useMutation<ShopLauncherResult, Error, void>({
    mutationFn: async () => {
      // OWNER CANON: second HUB link is immutable direct GetGems navigation.
      openVipNftExternal();
      return "vip_collection_opened";
    },
  });
}
