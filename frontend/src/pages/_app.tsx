import { TutorialRoot } from "../features/tutorial";
import { AdminAppearanceBoundary } from "../features/admin/AdminAppearanceBoundary";
import { BackgroundMusicController } from "../components/BackgroundMusicController";
import "../polyfills";
import { publicRuntimeValue } from "../lib/public-runtime";
import type { AppProps, NextWebVitalsMetric } from "next/app";
import Head from "next/head";
import dynamic from "next/dynamic";
import { useRouter } from "next/router";
import "../styles/globals.css";
import "../styles/ordinary-actions.css";
import "../styles/localized-label-fit.css";
// Admin-owned entry: only the active Admin shell and explicit Admin portals match.
import "../styles/admin-active-palette.css";
import "../styles/admin-primitives.css";
import "../styles/admin-users-presentation.css";
import "../styles/notification-text.css";
import "../styles/task-ad-dialog.css";
import "../styles/loading-indicator.css";
import "../styles/direct-deposit-dialog.css";
import "../styles/profile-avatar-dialog.css";
import "../styles/profile-template-layouts.css";
import React, {
  type Dispatch,
  type SetStateAction,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import {
  AuthSessionProvider,
  useAuthOwnerGlobalId,
  useAuthSessionController,
} from "../auth/AuthSessionProvider";
import {
  getEmbeddedDict,
  loadDict,
  resolveTelegramFaqLang,
  tFromDicts,
  type Dict,
  type Lang,
} from "../lib/i18n";
import {
  COUNTRY_HINT_EVENT,
  currentOwnerCountryHint,
  resolvePortugueseUiLocale,
} from "../lib/preferredCountry";
import portugueseBrazil from "../lib/portuguese-brazil.json";
import {
  applyTelegramCssVars,
  getTelegramColorScheme,
  getTelegramInitData,
  getTelegramLang,
  getTelegramUser,
  installTelegramNativeButtonPolicy,
  reconcileTelegramNativeButtons,
  onTelegramThemeChanged,
  onTelegramViewportChanged,
  setTelegramChromeColors,
  tgReady,
} from "../lib/telegram";
import { Layout } from "../components/Layout";
import { emptyOwnerSnapshot } from "../lib/browserFallback";
import { ShopLayout } from "../components/ShopLayout";
import { parsePortugueseShopLocale, parseShopEntryLocale, type ShopEntryLocale } from "../lib/portal/shopPresentationLocale";
import { PortugueseLocaleContext, type PortugueseLocale } from "../hooks/usePortugueseLocale";
import { SplashScreen } from "../components/SplashScreen";
import { useSnapshot } from "../hooks/useSnapshot";
import { NotificationPreferencesContext, notificationLanguage, useNotificationPreferencesController } from "../hooks/useNotificationPreferences";
import { useExchangePreview } from "../queries/useExchange";
import { usePanelsSummary } from "../queries/usePanels";
import { useCurrentAccountBalances } from "../hooks/useCurrentAccountBalances";
import { overlayVerifiedAccountBalances } from "../lib/accountBalancePresentation";
import { subscribeShopBalanceSignal } from "../lib/shopBalanceSignal";
import { refreshConfirmedAccountBalance } from "../queries/refreshConfirmedAccountBalance";
import {
  DEFAULT_SETTINGS,
  loadSettings,
  loadSettingsAsync,
  saveSettings,
  saveSettingsAsync,
  type UserSettings,
} from "../lib/settings";
import { fetchAdminAccess } from "../lib/admin";
import {cachedAdminView,captureAdminSession,forgetAdminView,isAdminSessionCurrent,isAdminUnavailableError,markAdminUnavailable,rememberAdminView,subscribeAdminView} from "../lib/adminViewState";
import {getAuthSessionRevision} from "../lib/auth-session";
import { createEfhcQueryClient, refreshStalePageQueries, restorePublicCatalogAfterMount } from "../lib/queryClient";
import { startActivitySync } from "../lib/frontendActivity";
import {
  getSkinKey,
  getUserLevel,
  getUserSkin,
} from "../lib/skins";
import { WalletProvider } from "../lib/wallet-provider";
import { NativeWalletBootstrapBridge } from "../lib/wallet-provider/NativeWalletBootstrapBridge";
import { NativeWalletSessionAdoption } from "../lib/wallet-provider/NativeWalletSessionAdoption";
import { emitRuntimeProgress } from "../lib/runtimeProgress";
import { recordWebVital } from "../services/webVitals.service";
import {
  recordImageFormatSupport,
} from "../services/imageFormatSupport.service";
import {
  buildTonConnectManifestUrl,
  resolveTonConnectReturnUrl,
  type HttpsUrl,
} from "../services/appShell.service";
import { useAppBackNavigation } from "../lib/appBackNavigation";
import { InterfaceCustomizationProvider } from
  "../components/interface-settings/InterfaceCustomizationProvider";

// Keep service-worker UI behavior but load its rarely visible status logic
// outside the shared _app JavaScript chunk; the component initially renders
// nothing and retains the same props, hooks and update policy.
const PwaRuntimeStatus = dynamic(
  () => import("../components/PwaRuntimeStatus").then(
    (module) => module.PwaRuntimeStatus,
  ),
  { ssr: false },
);

const SkinBackgroundController = dynamic(
  () => import("../components/SkinBackgroundController").then(
    (module) => module.SkinBackgroundController,
  ),
  { ssr: false },
);

const AdminVisualProofRouter = dynamic(
  () => import("../proof/AdminVisualProofRouter").then(
    (module) => module.AdminVisualProofRouter,
  ),
  { ssr: false },
);

const SHELL_BOOT_TIMEOUT_MS = 1800;
const SPLASH_FADE_MS = 120;
const useBeforePaintEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;
const SPLASH_UNMOUNT_MS = 420;

function browserSupportsServiceWorker(): boolean {
  return (
    typeof navigator !== "undefined" &&
    "serviceWorker" in navigator
  );
}


// A direct FAQ document opened in Telegram has a temporary presentation locale.
// This never becomes a saved preference, and a later in-app FAQ visit uses the
// ordinary language. The async Telegram SDK may arrive after React hydration.
function useTelegramFaqEntryLang(pathname: string): Lang | null {
  const directEntry = useRef(pathname === "/faq");
  const [entryLang, setEntryLang] = useState<Lang | null>(null);

  useBeforePaintEffect(() => {
    if (pathname !== "/faq") {
      directEntry.current = false;
      setEntryLang(null);
      return;
    }
    if (!directEntry.current) return;

    const sync = () => {
      // The SDK object alone also exists in ordinary browsers.
      if (getTelegramInitData() || getTelegramUser()) {
        setEntryLang(resolveTelegramFaqLang(getTelegramLang()));
      }
    };
    const sdk = document.querySelector<HTMLScriptElement>(
      'script[src="https://telegram.org/js/telegram-web-app.js"]',
    );
    sdk?.addEventListener("load", sync);
    sync();
    return () => sdk?.removeEventListener("load", sync);
  }, [pathname]);

  return pathname === "/faq" ? entryLang : null;
}

function subscribeCountryHint(onStoreChange: () => void) {
  window.addEventListener(COUNTRY_HINT_EVENT, onStoreChange);
  window.addEventListener("efhc:user-owner-changed", onStoreChange);
  return () => {
    window.removeEventListener(COUNTRY_HINT_EVENT, onStoreChange);
    window.removeEventListener("efhc:user-owner-changed", onStoreChange);
  };
}

const noCountryHint = () => null;

export function reportWebVitals(metric: NextWebVitalsMetric): void {
  recordWebVital(metric);
}

const SHOP_PRESENTATION_LOCALE_KEY = "EFHC_SHOP_PRESENTATION_LOCALE";

function forgetShopPresentationLocale(): void {
  try { window.sessionStorage.removeItem(SHOP_PRESENTATION_LOCALE_KEY); } catch { /* optional */ }
}

export default function App(props: AppProps) {
  const router = useRouter();
  if (router.pathname === "/invitation/[locale]") return <props.Component {...props.pageProps} />;
  return <GameApplication {...props}/>;
}

function GameApplication({ Component, pageProps }: AppProps) {
  const router = useRouter();
  const isBrowserShop = router.pathname === "/shop" || router.pathname.startsWith("/shop/") || router.pathname === "/browser-shop" || router.pathname.startsWith("/browser-shop/");
  const isAdminRoute = router.pathname.startsWith("/admin");
  const [queryClient] = useState(() => createEfhcQueryClient());
  // Restore only after hydration, before QueryObserver's passive subscription.
  useBeforePaintEffect(() => restorePublicCatalogAfterMount(queryClient), [queryClient]);
  useEffect(() => startActivitySync(), []);
  const pageEntry = useRef(router.pathname);
  useEffect(() => {
    if (pageEntry.current === router.pathname) return;
    pageEntry.current = router.pathname;
    void refreshStalePageQueries(queryClient, router.pathname);
  }, [queryClient, router.pathname]);

  const [tcManifestUrl, setTcManifestUrl] = useState<HttpsUrl>(() => {
    if (typeof window === "undefined") {
      return "https://placeholder.invalid/manifest.json";
    }
    return buildTonConnectManifestUrl(window.location.origin);
  });
  const [tcReturnUrl, setTcReturnUrl] = useState<HttpsUrl | undefined>(() =>
    resolveTonConnectReturnUrl(publicRuntimeValue("NEXT_PUBLIC_TWA_RETURN_URL")),
  );
  const [tgScheme, setTgScheme] = useState<"light" | "dark">("dark");

  const [settings, setSettings] = useState<UserSettings>(
    DEFAULT_SETTINGS,
  );
  const [settingsHydrated, setSettingsHydrated] = useState(false);
  const initialLocalSettingsRef = useRef<UserSettings | null>(null);
  const [userViewEpoch, setUserViewEpoch] = useState(0);
  useEffect(() => {
    const restoreLocal = () => {
      const next = loadSettings();
      initialLocalSettingsRef.current = next;
      setSettings(next);
    };
    const changed = () => {
      restoreLocal();
      setUserViewEpoch(value => value + 1);
    };
    window.addEventListener("efhc:user-owner-changed", changed);
    const ready = restoreLocal;
    window.addEventListener("efhc:user-settings-ready", ready);
    return () => {window.removeEventListener("efhc:user-owner-changed", changed);window.removeEventListener("efhc:user-settings-ready", ready);};
  }, []);
  // Embedded dictionaries let the offline shell render without HTTP latency.
  const [uiDictLoaded, setUiDictLoaded] = useState(true);
  const [ruDictLoaded, setRuDictLoaded] = useState(true);
  const [descDictLoaded, setDescDictLoaded] = useState(true);
  const [storedPreferredLang, setLang] = useState<Lang>("en");
  const [shopEntryLocale, setShopEntryLocale] = useState<ShopEntryLocale | null>(null);
  const shopEntryLocaleDismissed = useRef(false);
  const shopEntryLocaleActive = useRef(false);
  const shopLocaleQuery = router.query.shopLocale;
  useEffect(() => {
    if (!isBrowserShop) {
      if (shopEntryLocaleActive.current) forgetShopPresentationLocale();
      shopEntryLocaleActive.current = false;
      shopEntryLocaleDismissed.current = false;
      setShopEntryLocale(null);
      return;
    }
    shopEntryLocaleActive.current = true;
    if (!router.isReady || shopEntryLocaleDismissed.current) return;
    const locale = parseShopEntryLocale(shopLocaleQuery);
    if (locale) {
      setShopEntryLocale(locale);
      try { window.sessionStorage.setItem(SHOP_PRESENTATION_LOCALE_KEY, locale); } catch { /* optional */ }
      return;
    }
    try {
      setShopEntryLocale(parseShopEntryLocale(window.sessionStorage.getItem(SHOP_PRESENTATION_LOCALE_KEY)));
    } catch { /* retain an in-memory choice */ }
  }, [isBrowserShop, router.isReady, shopLocaleQuery]);
  const clearShopEntryLocale = useCallback(() => {
    shopEntryLocaleDismissed.current = true;
    // A reload must not reapply a dismissed hint. Preserve the other URL bytes.
    const { pathname, search, hash } = window.location;
    const query = search.slice(1).split("&").filter(part => !part.startsWith("shopLocale=")).join("&");
    if (query !== search.slice(1)) {
      window.history.replaceState(window.history.state, "", pathname + (query ? "?" + query : "") + hash);
    }
    forgetShopPresentationLocale();
    setShopEntryLocale(null);
  }, []);
  const entry = isBrowserShop ? shopEntryLocale : null;
  const inheritedShopLocale = parsePortugueseShopLocale(entry);
  // Keep the native preference intact; the incoming Shop hint is presentation-only.
  const preferredLang: Lang = entry && entry !== "pt-PT" && entry !== "pt-BR" ? entry : storedPreferredLang;
  const lang = useTelegramFaqEntryLang(router.pathname) ?? (entry === "nl" ? "nl" : inheritedShopLocale ? "pt" : preferredLang);
  const countryHint = useSyncExternalStore(subscribeCountryHint, currentOwnerCountryHint, noCountryHint);
  const countryPortugueseLocale = resolvePortugueseUiLocale(
    lang, settings.preferred_country, settings.preferred_country_manually_set, countryHint,
  );
  // The Shop link carries the app's selected edition. Country is only a fallback.
  const shopVariant = inheritedShopLocale;
  const preferredPortugueseLocale = settings.portuguese_locale ?? shopVariant ?? countryPortugueseLocale;
  const portugueseLocale = lang === "pt" ? (shopVariant ?? preferredPortugueseLocale) : null;
  const [uiDict, setUiDict] = useState<Dict>(() =>
    getEmbeddedDict("en"),
  );
  const [ruDict, setRuDict] = useState<Dict>(() =>
    getEmbeddedDict("ru"),
  );
  const [descDict, setDescDict] = useState<Dict>(() =>
    getEmbeddedDict("en"),
  );

  const [telegramProviderId, setTelegramProviderId] = useState<number | null>(null);
  const [telegramName, setTelegramName] = useState<string>("");
  const [telegramAvatarUrl, setTelegramAvatarUrl] = useState<
    string | null
  >(null);

  const applyTheme = (mode: UserSettings["theme_mode"]) => {
    if (typeof document === "undefined") return;
    const tg = getTelegramColorScheme() || "dark";
    const eff = mode === "auto" ? tg : mode;
    document.documentElement.dataset.theme = eff;
    // Keep Telegram chrome aligned with Telegram tokens (best effort).
    // Telegram API accepts either theme keywords (e.g. "bg_color")
    // or a color string. Prefer computed token values if present.
    if (typeof window !== "undefined") {
      const styles = getComputedStyle(document.documentElement);
      const bg = styles.getPropertyValue("--tg-bg").trim();
      const sec = styles.getPropertyValue("--tg-secondary-bg").trim();
      const bgColor = bg || "bg_color";
      const secColor = sec || bg || "bg_color";
      setTelegramChromeColors(bgColor, secColor);
    }
  };

  useEffect(() => {
    if (typeof window === "undefined") return;
    const runtimeWindow = window as Window & {
      requestIdleCallback?: (callback: IdleRequestCallback) => number;
      cancelIdleCallback?: (id: number) => void;
    };
    if (runtimeWindow.requestIdleCallback) {
      const id = runtimeWindow.requestIdleCallback(() => {
        void recordImageFormatSupport();
      });
      return () => runtimeWindow.cancelIdleCallback?.(id);
    }
    const id = window.setTimeout(() => {
      void recordImageFormatSupport();
    }, 1200);
    return () => window.clearTimeout(id);
  }, []);

  useBeforePaintEffect(() => {
    if (typeof window === "undefined") return;
    try {
      setTcManifestUrl(buildTonConnectManifestUrl(window.location.origin));
    } catch {
      // keep fallback
    }
    try {
      setTcReturnUrl(resolveTonConnectReturnUrl(publicRuntimeValue("NEXT_PUBLIC_TWA_RETURN_URL")));
    } catch {
      // keep fallback
    }
    tgReady();
    applyTelegramCssVars();
    const u = getTelegramUser();
    setTelegramProviderId(u?.id ?? null);
    setTelegramName(u?.username || u?.first_name || "");
    setTelegramAvatarUrl((u as any)?.photo_url || null);

    const s = loadSettings();
    initialLocalSettingsRef.current = s;
    const currentScheme = getTelegramColorScheme() || "dark";
    setTgScheme(currentScheme);
    setSettings(s);
    setLang(s.lang);
    // Local UI is usable immediately. Telegram is optional synchronization,
    // never a prerequisite for selected language, theme or page rendering.
    setSettingsHydrated(true);
    void loadSettingsAsync()
      .then((next) => {
        // Hydration is not a user change. Preserve the restored owner model
        // locally without echoing it back to Telegram CloudStorage.
        initialLocalSettingsRef.current = next;
        saveSettings(next);
        setSettings(next);
        setLang(next.lang);
        applyTheme(next.theme_mode);
      })
      .catch(() => { initialLocalSettingsRef.current = null; });

    // Apply theme immediately and then subscribe
    // to Telegram theme changes.
    applyTheme(s.theme_mode);
    const off = onTelegramThemeChanged(() => {
      // Use latest persisted settings to avoid stale closure.
      const latest = loadSettings();
      const nextScheme = getTelegramColorScheme() || "dark";
      setTgScheme(nextScheme);
      applyTelegramCssVars();
      applyTheme(latest.theme_mode);
    });

    const offNativeButtons = installTelegramNativeButtonPolicy();
    const offVp = onTelegramViewportChanged(() => undefined);
    router.events.on("routeChangeComplete", reconcileTelegramNativeButtons);

    return () => {
      off();
      offVp();
      offNativeButtons();
      router.events.off("routeChangeComplete", reconcileTelegramNativeButtons);
    };
  }, []);

  useEffect(() => {
    if (!settingsHydrated) return;
    // Persist settings only after stored settings were loaded.
    // Do not write default preferences to Telegram before a fresh device
    // has had the chance to restore its older saved cloud preferences.
    if (settings !== initialLocalSettingsRef.current) void saveSettingsAsync(settings);
    setLang(settings.lang);
    applyTheme(settings.theme_mode);
  }, [settings, settingsHydrated]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    document.documentElement.lang = portugueseLocale ?? lang;
    document.documentElement.dir = "ltr";
    document.documentElement.dataset.efhcLocale = lang;
  }, [lang, portugueseLocale]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    if (settings.reduce_motion) {
      document.documentElement.dataset.reduceMotion = "1";
      return;
    }
    delete (document.documentElement.dataset as any).reduceMotion;
  }, [settings.reduce_motion]);

  useEffect(() => {
    let active = true;
    setRuDict(getEmbeddedDict("ru"));
    loadDict("ru")
      .then((dict) => {
        if (!active) return;
        setRuDict(dict);
      })
      .catch(() => {
        if (!active) return;
        setRuDict(getEmbeddedDict("ru"));
      })
      .finally(() => {
        if (active) setRuDictLoaded(true);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    const fallback = getEmbeddedDict(lang);
    setUiDict(fallback);
    setDescDict(fallback);
    loadDict(lang)
      .then((dict) => {
        if (!active) return;
        setUiDict(dict);
        setDescDict(dict);
      })
      .catch(() => {
        if (!active) return;
        const fallback = getEmbeddedDict(lang);
        setUiDict(fallback);
        setDescDict(fallback);
      })
      .finally(() => {
        if (!active) return;
        setUiDictLoaded(true);
        setDescDictLoaded(true);
      });
    return () => {
      active = false;
    };
  }, [lang]);

  const localizedUiDict = portugueseLocale === "pt-BR" ? portugueseBrazil : uiDict;
  const localizedDescDict = portugueseLocale === "pt-BR" ? portugueseBrazil : descDict;

  return (
    <>
      <Head>
        {isAdminRoute ? (
          <>
            <link rel="stylesheet" href={`${router.basePath}/FRONTEND_v866.css`} data-efhc-visual-authority="frozen-v866" />
            <link rel="stylesheet" href={`${router.basePath}/responsive-layout.css`} data-efhc-visual-patch="mobile-width-only-v923" />
          </>
        ) : null}
        <link rel="manifest" href={`${router.basePath}/manifest.webmanifest`} />
        <link rel="icon" href={`${router.basePath}/favicon.ico`} />
        <meta name="theme-color" content="black" />
        <meta name="application-name" content="EFHC Bot" />
        <meta name="apple-mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-title" content="EFHC Bot" />
      </Head>
      {/* A stylesheet link is allowed in body. Keep USER visual authority after
          Next's generated head CSS on both SSR and client navigation. next/head
          puts these links BEFORE the compiled legacy CSS, reversing the canon.
          Admin retains its existing stylesheet order; Shop owns its own styles. */}
      {!isAdminRoute && !isBrowserShop ? (
        <>
          <link rel="stylesheet" href={`${router.basePath}/FRONTEND_v866.css`} data-efhc-visual-authority="frozen-v866" />
          <link rel="stylesheet" href={`${router.basePath}/responsive-layout.css`} data-efhc-visual-patch="mobile-width-only-v923" />
          <link rel="stylesheet" href={`${router.basePath}/user-shell.css`} data-efhc-visual-adapter="user-shell" />
          <link rel="stylesheet" href={`${router.basePath}/react-viewport.css`} data-efhc-visual-adapter="react-host" />
          <link rel="stylesheet" href={`${router.basePath}/exchange-withdraw-material.css`} data-efhc-visual-adapter="exchange-withdraw" />
          <link rel="stylesheet" href={`${router.basePath}/referrals.css`} data-efhc-visual-adapter="referrals" />
          <link rel="stylesheet" href={`${router.basePath}/progress-models.css`} data-efhc-visual-adapter="progress-models" />
        </>
      ) : null}
      {isAdminRoute && !isBrowserShop ? (
        <>
          <link rel="stylesheet" href={`${router.basePath}/user-shell.css`} data-efhc-visual-adapter="shared-admin-header" />
          <link rel="stylesheet" href={`${router.basePath}/react-viewport.css`} data-efhc-visual-adapter="shared-admin-viewport" />
        </>
      ) : null}
      {!isBrowserShop ? <>
        <link rel="stylesheet" href={`${router.basePath}/react-runtime-layout.css`} data-efhc-visual-adapter="runtime-layout" />
        <link rel="stylesheet" href={`${router.basePath}/header-theme-material.css`} data-efhc-visual-adapter="header-material" />
      </> : null}
      {/* OWNER cycle 0038: one-pixel contours; after frozen and runtime CSS. */}
      {!isBrowserShop ? (
        <link rel="stylesheet" href={`${router.basePath}/frame-thickness-contract.css`} data-efhc-frame-width-contract="1px" />
      ) : null}
      <WalletProvider
        manifestUrl={tcManifestUrl}
        nativeScopedWalletEnabled={!isBrowserShop && !isAdminRoute}
        shopScopedWalletEnabled={isBrowserShop}
        returnUrl={tcReturnUrl}
        restoreConnection={
          // GitHub Pages is now a real wallet-integration TEST surface.
          // Honor the E2E disable flag only outside the deployed Pages app;
          // the already-registered v907 YAML still sets it to 1.
          process.env.NEXT_PUBLIC_EFHC_E2E_DISABLE_TONCONNECT_RESTORE === "1"
            && process.env.NEXT_PUBLIC_EFHC_PAGES_PREVIEW !== "1"
            ? false
            : undefined
        }
        language={lang}
        themeMode={settings.theme_mode}
        telegramScheme={tgScheme}
      >
        <QueryClientProvider client={queryClient}>
          <AuthSessionProvider>
            <NativeWalletBootstrapBridge manifestUrl={tcManifestUrl} />
            <NativeWalletSessionAdoption enabled={!isBrowserShop && !isAdminRoute} />
            {/* A new native browser guest must not remount the independently
                signed Shop checkout. Native USER/Admin owner resets stay intact. */}
            <InterfaceCustomizationProvider
              key={isBrowserShop ? "browser-shop-scoped" : userViewEpoch}
              settings={settings}
              setSettings={setSettings}
            >
              <PortugueseLocaleContext.Provider value={portugueseLocale}>
                <AppInner
                  Component={Component}
                  pageProps={pageProps}
                  lang={lang}
                  uiDict={localizedUiDict}
                  ruDict={ruDict}
                  descDict={localizedDescDict}
                  telegramProviderId={telegramProviderId}
                  telegramName={telegramName}
                  telegramAvatarUrl={telegramAvatarUrl}
                  settings={settings}
                  setSettings={setSettings}
                  settingsHydrated={settingsHydrated}
                  tgScheme={tgScheme}
                  uiDictLoaded={uiDictLoaded}
                  ruDictLoaded={ruDictLoaded}
                  descDictLoaded={descDictLoaded}
                  portugueseLocale={portugueseLocale}
                  clearShopEntryLocale={clearShopEntryLocale}
                />
              </PortugueseLocaleContext.Provider>
            </InterfaceCustomizationProvider>
          </AuthSessionProvider>
        </QueryClientProvider>
      </WalletProvider>
    </>
  );
}

function AppInner(props: {
  portugueseLocale: PortugueseLocale | null;
  clearShopEntryLocale: () => void;
  Component: AppProps["Component"];
  pageProps: AppProps["pageProps"];
  lang: Lang;
  uiDict: Dict;
  ruDict: Dict;
  descDict: Dict;
  telegramProviderId: number | null;
  telegramName: string;
  telegramAvatarUrl: string | null;
  settings: UserSettings;
  setSettings: Dispatch<SetStateAction<UserSettings>>;
  settingsHydrated: boolean;
  tgScheme: "light" | "dark";
  uiDictLoaded: boolean;
  ruDictLoaded: boolean;
  descDictLoaded: boolean;
}) {
  const {
    Component,
    pageProps,
    lang,
    uiDict,
    ruDict,
    descDict,
    telegramProviderId,
    telegramName,
    telegramAvatarUrl,
    settings,
    setSettings,
    settingsHydrated,
    tgScheme,
    uiDictLoaded,
    ruDictLoaded,
    descDictLoaded,
  } = props;

  const router = useRouter();
  useAppBackNavigation(router);

  const isBrowserShop = router.pathname === "/shop" || router.pathname.startsWith("/shop/") || router.pathname === "/browser-shop" || router.pathname.startsWith("/browser-shop/");
  const [adminVisualProofPath, setAdminVisualProofPath] = useState<
    string | null
  >(null);
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (!router.pathname.startsWith("/admin")) {
      setAdminVisualProofPath(null);
      return;
    }
    const candidate = (window as typeof window & {
      __EFHC_ADMIN_PROOF_PATH__?: string;
    }).__EFHC_ADMIN_PROOF_PATH__;
    // Public Pages is a deliberately read-only visual lab. Never reuse this
    // bypass for production or authenticated Admin access.
    const pagesAdminPreview =
      process.env.NEXT_PUBLIC_EFHC_PAGES_PREVIEW === "1" &&
      process.env.NEXT_PUBLIC_EFHC_ADMIN_VISUAL_PROOF === "1" &&
      process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE !== "demo_backend";
    const visualRoutes = new Set([
      "/admin", "/admin/ads", "/admin/api-workbench", "/admin/bonuses", "/admin/bank",
      "/admin/diagnostics", "/admin/efhc-deposits", "/admin/emergency", "/admin/hub",
      "/admin/logs", "/admin/panels", "/admin/panels-referrals", "/admin/referrals",
      "/admin/reports", "/admin/shop",
      "/admin/system", "/admin/tasks", "/admin/users",
      "/admin/vip-nft", "/admin/user-history", "/admin/withdrawals",
    ]);
    if (pagesAdminPreview && visualRoutes.has(router.pathname)) {
      setAdminVisualProofPath(router.pathname);
      return;
    }
    if (!candidate?.startsWith("/admin")) return;

    const hostname = window.location.hostname;
    const localAutomationProof = Boolean(
      window.navigator.webdriver
      && ["127.0.0.1", "localhost", "::1"].includes(hostname),
    );
    const configuredProof =
      process.env.NEXT_PUBLIC_EFHC_ADMIN_VISUAL_PROOF === "1";
    if ((configuredProof || localAutomationProof) && process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE !== "demo_backend") {
      setAdminVisualProofPath(candidate);
    }
  }, [router.pathname]);

  // On static public Pages, resolve the visual preview path synchronously.
  // No administrator identity, credentials, or backend permissions are granted.
  const pagesPreviewAdminPath =
    process.env.NEXT_PUBLIC_EFHC_PAGES_PREVIEW === "1" &&
    process.env.NEXT_PUBLIC_EFHC_ADMIN_VISUAL_PROOF === "1" &&
    process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE !== "demo_backend" &&
    [
      "/admin", "/admin/ads", "/admin/api-workbench", "/admin/bonuses",
      "/admin/bank", "/admin/diagnostics", "/admin/efhc-deposits",
      "/admin/emergency", "/admin/hub", "/admin/logs", "/admin/panels",
      "/admin/panels-referrals", "/admin/referrals", "/admin/reports",
      "/admin/shop", "/admin/system", "/admin/tasks", "/admin/users",
      "/admin/vip-nft", "/admin/user-history", "/admin/withdrawals",
    ].includes(router.pathname)
      ? router.pathname
      : null;
  const effectiveAdminVisualProofPath =
    pagesPreviewAdminPath || (adminVisualProofPath === router.pathname ? adminVisualProofPath : null);

  // Snapshot is cached via React Query.
  const {
    snap,
    status: snapshotStatus,
    loading: snapshotLoading,
    refreshing: snapshotRefreshing,
    refresh: refreshSnapshot,
    updatedAt: snapshotUpdatedAt,
    verifiedRead: snapshotVerifiedRead,
  } = useSnapshot();
  const notificationAppScope = settingsHydrated && !isBrowserShop &&
    !router.pathname.startsWith("/admin") && !router.pathname.startsWith("/shop") &&
    !router.pathname.startsWith("/faq");
  const notifications = useNotificationPreferencesController({
    snap, verifiedRead: snapshotVerifiedRead, refreshing: snapshotRefreshing,
  }, notificationAppScope);
  // Keep server reads in the authenticated app shell so Energy remains
  // renderable without a session/provider (protected-page persistence).
  const energyAvailablePreview = useExchangePreview(router.pathname === "/");
  const energyPanelsSummary = usePanelsSummary(router.pathname === "/");
  const currentAccountBalances = useCurrentAccountBalances();
  const accountQueryClient = useQueryClient();
  const authSession = useAuthSessionController();
  const globalId = useAuthOwnerGlobalId();
  const accountRevision = getAuthSessionRevision();
  useEffect(() => {
    // The separate Shop window emits a confirmed order signal. The
    // authenticated app shell owns the balance on every page. Shop's
    // own mutation hooks already refresh its account, so don't echo it.
    if (isBrowserShop || !globalId || authSession.status !== "authenticated" ||
        authSession.context?.global_id !== globalId) return;
    let active = true;
    const current = () => active && accountRevision === getAuthSessionRevision();
    const stop = subscribeShopBalanceSignal(globalId, () => {
      void refreshConfirmedAccountBalance(accountQueryClient, globalId,
        accountRevision, current);
    }, current);
    return () => { active = false; stop(); };
  }, [accountQueryClient, accountRevision, authSession.status,
    authSession.context?.global_id, globalId, isBrowserShop]);
  const [adminAccessState, setAdminAccessState] = useState<
    "checking" | "allowed" | "readonly" | "denied"
  >("checking");

  const adminSessionRevision = getAuthSessionRevision();
  useEffect(() => {
    let active = true;
    let checking = false;
    if (authSession.status !== "authenticated" || globalId === null) {
      setAdminAccessState(
        authSession.status === "restoring" || authSession.status === "authenticating"
          ? "checking" : "denied",
      );
      return () => { active = false; };
    }
    const refresh = () => {
      if (checking) return;
      const session = captureAdminSession();
      if (!session) { setAdminAccessState("denied"); return; }
      checking = true;
      if (!cachedAdminView(globalId)) setAdminAccessState("checking");
      void fetchAdminAccess()
        .then((access) => {
          if (!active || !isAdminSessionCurrent(session)) return;
          const confirmed = access?.global_id === globalId && rememberAdminView(globalId, session);
          if (!confirmed) forgetAdminView(globalId, session);
          setAdminAccessState(confirmed ? "allowed" : "denied");
        })
        .catch((error) => {
          if (!active || !isAdminSessionCurrent(session)) return;
          const offline = isAdminUnavailableError(error) && markAdminUnavailable(globalId);
          if (!offline) forgetAdminView(globalId, session);
          setAdminAccessState(offline ? "readonly" : "denied");
        })
        .finally(() => { checking = false; });
    };
    const offline = () => { if (markAdminUnavailable(globalId)) setAdminAccessState("readonly"); };
    refresh();
    window.addEventListener("online", refresh);
    window.addEventListener("offline", offline);
    const unsubscribe = subscribeAdminView(() => setAdminAccessState(cachedAdminView(globalId) || "denied"));
    return () => {
      active = false;
      unsubscribe();
      window.removeEventListener("online", refresh);
      window.removeEventListener("offline", offline);
    };
  }, [authSession.status, globalId, adminSessionRevision]);

  // The signed account read is authoritative for balances. A newer React
  // Query timestamp on a restored sync snapshot cannot override this read.
  // Profile/energy fields continue to come from their existing snapshot.
  const visibleSnap = useMemo(() => overlayVerifiedAccountBalances(
    snap ?? emptyOwnerSnapshot(),
    authSession.status === "authenticated" ? currentAccountBalances.data : null,
    globalId,
  ), [
    snap, authSession.status, currentAccountBalances.data, globalId,
  ]);
  const snapshotMode = globalId === null ? "browser-preview" : "live";
  const visibleSnapshotStatus = globalId === null
    ? "success"
    : snapshotStatus;
  const confirmedActivePanels =
    globalId && visibleSnap.profile.global_id === globalId &&
    energyPanelsSummary.isFetchedAfterMount &&
    energyPanelsSummary.isSuccess && !energyPanelsSummary.isRefetchError
      ? energyPanelsSummary.data?.active_count ?? null
      : null;

  const isVip = Boolean(visibleSnap.profile.is_vip);
  // Admin access is server-authoritative via /admin/access.
  // Telegram provider subject is not an admin/business owner credential.
  const isAdmin =
    authSession.status === "authenticated"
    && globalId !== null
    && (adminAccessState === "allowed" || adminAccessState === "readonly")
    && cachedAdminView(globalId) !== null;

  const [shopSkinBgUrl, setShopSkinBgUrl] = useState<
    string | null
  >(null);
  const { clearShopEntryLocale } = props;
  const handleSetLang = useCallback((next: Lang, portugueseLocale?: PortugueseLocale, tutorial = false) => {
    if (isBrowserShop && (next !== lang || portugueseLocale)) clearShopEntryLocale();
    const locale = notificationLanguage(next, portugueseLocale ?? (next === "pt" ? settings.portuguese_locale : null));
    const owner = notifications.rememberLanguageChoice(locale, tutorial && router.pathname.startsWith("/faq"));
    setSettings((current) => ({
      ...current,
      lang: next,
      ...(portugueseLocale ? { portuguese_locale: portugueseLocale } : {}),
      notification_language_choice: owner ? { owner, locale }
        : current.notification_language_choice ?? null,
    }));
  }, [clearShopEntryLocale, isBrowserShop, lang, settings.portuguese_locale, setSettings, notifications.rememberLanguageChoice, router.pathname]);
  const handleTutorialSetLang = useCallback((next: Lang, edition?: PortugueseLocale) => {
    handleSetLang(next, edition, true);
  }, [handleSetLang]);

  const [showSplash, setShowSplash] = useState(true);
  const [splashMounted, setSplashMounted] = useState(true);
  const [splashDone, setSplashDone] = useState(false);
  const [shellTimeoutReady, setShellTimeoutReady] = useState(false);
  // Serwist updates run independently of first paint; the React splash
  // does not wait for a custom service worker/bootstrap cache gate.
  const splashReady = useMemo(() => {
    // Browser/PWA must never stay blank because Telegram data
    // or locale files are temporarily unavailable.  Missing
    // dictionaries fall back to keys/RU defaults; missing Telegram
    // data falls back to a visible browser snapshot.
    const dictsDone = uiDictLoaded && ruDictLoaded && descDictLoaded;
    const tgReadyState =
      globalId === null || Boolean(snap) || !snapshotLoading;
    return dictsDone && tgReadyState;
  }, [
    descDictLoaded,
    ruDictLoaded,
    snap,
    snapshotLoading,
    globalId,
    uiDictLoaded,
  ]);

  const effectiveSplashReady = splashReady || shellTimeoutReady;
  const shellProgress = useMemo(() => {
    const steps = [
      uiDictLoaded,
      ruDictLoaded,
      descDictLoaded,
      globalId === null || Boolean(snap) || !snapshotLoading,
    ];
    const complete = steps.filter(Boolean).length;
    return effectiveSplashReady
      ? 100
      : Math.max(8, Math.round((complete / steps.length) * 92));
  }, [
    descDictLoaded,
    effectiveSplashReady,
    ruDictLoaded,
    snap,
    snapshotLoading,
    globalId,
    uiDictLoaded,
  ]);

  useEffect(() => {
    emitRuntimeProgress({
      channel: "shell",
      value: shellProgress,
      complete: shellProgress >= 100,
    });
  }, [shellProgress]);

  const isAdminRoute = Boolean(effectiveAdminVisualProofPath)
    || router.pathname === "/admin"
    || router.pathname.startsWith("/admin/");
  // Routes are immutable UI surfaces. A backend/identity failure may block
  // protected data and operations, never delete a page or redirect away.
  // Open TEST Pages keeps the static Admin UI mounted even during API outage.
  // API authorization remains solely server-controlled in production.
  const adminGuardCanDecide = adminAccessState !== "checking";
  const adminRouteBlocked = isAdminRoute
    && adminGuardCanDecide
    && !isAdmin
    && !effectiveAdminVisualProofPath;
  const adminRouteChecking = isAdminRoute
    && !isAdmin
    && !effectiveAdminVisualProofPath
    && !adminRouteBlocked;
  // Do not route.replace("/") on failed auth/backend: stay on deep link.


  useEffect(() => {
    if (splashDone || splashReady) {
      setShellTimeoutReady(false);
      return;
    }
    const id = window.setTimeout(() => {
      setShellTimeoutReady(true);
    }, SHELL_BOOT_TIMEOUT_MS);
    return () => window.clearTimeout(id);
  }, [splashDone, splashReady]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const root = document.documentElement;
    if (effectiveSplashReady) {
      root.dataset.efhcShell = "ready";
      delete root.dataset.efhcLoadingReason;
      return;
    }
    root.dataset.efhcShell = "booting";
    root.dataset.efhcLoadingReason = "shell-startup";
  }, [effectiveSplashReady]);

  const t = useMemo(
    () => (key: string) => tFromDicts(key, uiDict, ruDict),
    [uiDict, ruDict],
  );


  useEffect(() => {
    if (typeof document === "undefined") return;
    const total = visibleSnap.profile.total_generated_kwh || "0";
    const level = getUserLevel(total);
    const skin = getUserSkin(level);
    const key = getSkinKey(level);
    document.documentElement.dataset.skin = key;
    document.documentElement.style.setProperty("--gold", skin.accent_1);
    document.documentElement.style.setProperty(
      "--gold-2",
      skin.accent_2,
    );
    document.documentElement.style.setProperty("--energy", skin.energy);
  }, [visibleSnap.profile.total_generated_kwh]);

  useEffect(() => {
    if (splashDone) return;
    if (!effectiveSplashReady) {
      setShowSplash(true);
      setSplashMounted(true);
      return;
    }
    const fadeId = window.setTimeout(() => {
      setShowSplash(false);
    }, SPLASH_FADE_MS);
    const unmountId = window.setTimeout(() => {
      setSplashMounted(false);
      setSplashDone(true);
    }, SPLASH_UNMOUNT_MS);
    return () => {
      window.clearTimeout(fadeId);
      window.clearTimeout(unmountId);
    };
  }, [effectiveSplashReady, splashDone]);

  // A single feature root spans USER and Shop; its controller lives in the module.
  const withTutorial=(content:React.ReactNode)=><NotificationPreferencesContext.Provider value={{ ...notifications, chooseLanguage: handleSetLang }}><TutorialRoot ready={splashDone&&settingsHydrated}
    disabled={isAdminRoute} settings={settings} lang={lang} locale={props.portugueseLocale} t={t} selectLanguage={handleTutorialSetLang}>{content}</TutorialRoot></NotificationPreferencesContext.Provider>;
  if (isBrowserShop) {
    return withTutorial(
      <ShopLayout
        portugueseLocale={props.portugueseLocale}
        lang={lang}
        uiDict={uiDict}
        ruDict={ruDict}
        descDict={descDict}
        telegramName={telegramName}
        telegramAvatarUrl={telegramAvatarUrl}
        snapshot={visibleSnap}
        isVip={isVip}
        isAdmin={isAdmin}
        settings={settings}
        setLang={handleSetLang}
        setSettings={setSettings}
      >
        <PwaRuntimeStatus t={t} enabled={browserSupportsServiceWorker()} headless />
          <Component
            {...pageProps}
            snap={visibleSnap}
            settings={settings}
            setSettings={setSettings}
            tgScheme={tgScheme}
            snapshotStatus={visibleSnapshotStatus}
            snapshotMode={snapshotMode}
            snapshotRefreshing={snapshotRefreshing}
            refreshSnapshot={() => {
              void refreshSnapshot();
            }}
          />
      </ShopLayout>
    );
  }

  return withTutorial(
    <>
      {splashMounted ? (
        <SplashScreen
          visible={showSplash}
          progress={shellProgress}
          label={t("common.loading")}
        />
      ) : null}
      <BackgroundMusicController enabled={settingsHydrated && settings.music_enabled} />
      <PwaRuntimeStatus t={t} enabled={browserSupportsServiceWorker()} headless />
      {telegramProviderId && effectiveSplashReady ? (
        <SkinBackgroundController
          onChange={setShopSkinBgUrl}
        />
      ) : null}
      <AdminAppearanceBoundary active={isAdminRoute} settings={settings}>
      <Layout
        lang={lang}
        uiDict={uiDict}
        ruDict={ruDict}
        descDict={descDict}
        telegramProviderId={telegramProviderId}
        telegramName={telegramName}
        telegramAvatarUrl={telegramAvatarUrl}
        snapshot={visibleSnap}
        isVip={isVip}
        isAdmin={isAdmin || Boolean(effectiveAdminVisualProofPath)}
        settings={settings}
        setLang={handleSetLang}
        setSettings={setSettings}
        shopSkinBgUrl={shopSkinBgUrl}
      >
          {adminRouteBlocked || adminRouteChecking ? (
            <AdminRouteGuardState checking={adminRouteChecking} t={t} />
          ) : effectiveAdminVisualProofPath ? (
            <AdminVisualProofRouter
              path={effectiveAdminVisualProofPath}
              pageProps={{
                ...pageProps,
                snap: visibleSnap,
                settings,
                setSettings,
                tgScheme,
                uiDictLoaded,
                ruDictLoaded,
                descDictLoaded,
                snapshotStatus: visibleSnapshotStatus,
                snapshotMode,
                snapshotRefreshing,
                refreshSnapshot: () => {
                  void refreshSnapshot();
                },
              }}
            />
          ) : (
            <Component
              {...pageProps}
                  snap={visibleSnap}
              settings={settings}
              setSettings={setSettings}
              tgScheme={tgScheme}
              uiDictLoaded={uiDictLoaded}
              ruDictLoaded={ruDictLoaded}
              descDictLoaded={descDictLoaded}
              snapshotStatus={visibleSnapshotStatus}
              snapshotMode={snapshotMode}
              snapshotRefreshing={snapshotRefreshing}
              snapshotUpdatedAt={snapshotUpdatedAt}
              confirmedActivePanels={confirmedActivePanels}
              confirmedAvailableKwh={energyAvailablePreview.data?.available_kwh ?? null}
              refreshSnapshot={() => {
                void refreshSnapshot();
              }}
            />
          )}
      </Layout>
      </AdminAppearanceBoundary>
    </>
  );
}


function AdminRouteGuardState(props: {
  checking: boolean;
  t: (key: string) => string;
}) {
  const title = props.checking
    ? props.t("admin_guard.checking_title")
    : props.t("admin_guard.blocked_title");
  const text = props.checking
    ? props.t("admin_guard.checking_text")
    : props.t("admin_guard.blocked_text");

  return (
    <section
      className="admin-route-guard"
      data-admin-client-route-guard="1329"
      data-admin-route-guard-state={props.checking ? "checking" : "blocked"}
    >
      <div className="admin-route-guard_card">
        <span className="admin-route-guard_eyebrow">EFHC Admin</span>
        <h1>{title}</h1>
        <p>{text}</p>
      </div>
    </section>
  );
}
