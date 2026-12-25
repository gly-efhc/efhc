import type { Lang } from "../lib/i18n";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { usePortugueseLocale } from "../hooks/usePortugueseLocale";
import { appendShopPresentationLocale } from "../lib/portal/shopPresentationLocale";

import {
  openShopExternal,
  openVipNftExternal,
  type ShopLauncherResult,
} from "../lib/portal/shopLauncher";
import { createBrowserShopAccessKey } from "../services/browserShop.service";
import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import { getAuthSessionRevision } from "../lib/auth-session";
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


export function useVipNftLauncher() {
  return useMutation<ShopLauncherResult, Error, void>({
    mutationFn: async () => {
      // OWNER CANON: second HUB link is immutable direct GetGems navigation.
      openVipNftExternal();
      return "vip_collection_opened";
    },
  });
}
