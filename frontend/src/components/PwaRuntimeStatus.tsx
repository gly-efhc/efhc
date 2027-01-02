import React, {useEffect, useRef} from "react";
import Router from "next/router";
import {useQueryClient} from "@tanstack/react-query";
import {appBasePath} from "../lib/appBasePath";
import {getPwaPublicCacheRevision, isPwaAdActive, isPwaMaintenancePending, requestPwaUpdate} from "../lib/pwaUpdateRequest";
import {getTelegramWebApp} from "../lib/telegram";
import {useWalletProvider} from "../lib/wallet-provider";

/** Serwist is the only owner of the HTTP cache and service worker lifecycle.
 * The app merely requests browser-native update checks and can defer a React
 * reload while a form, mutation or wallet handoff is active.
 * No custom cache policy, cache status scan, install protocol or GC.
 */
export function PwaRuntimeStatus(props: {
  t: (key: string) => string;
  enabled?: boolean;
  headless?: boolean;
}): React.JSX.Element | null {
  const queryClient = useQueryClient();
  const {modalOpened: walletModalOpened} = useWalletProvider();
  const walletModalRef = useRef(walletModalOpened);
  walletModalRef.current = walletModalOpened;

  useEffect(() => {
    if (props.enabled === false || !("serviceWorker" in navigator)) return;
    const local = ["localhost", "127.0.0.1", "::1"].includes(location.hostname);
    if (location.protocol !== "https:" && !local) return;
    const base = appBasePath();
    const scope = `${base || ""}/`;
    let disposed = false;
    let registration: ServiceWorkerRegistration | null = null;
    let lastActivityAt = Date.now();
    let refreshPending = false;
    let oldController = navigator.serviceWorker.controller;
    let handoffPending = false;
    let checkingActivation = false;
    let lastActivationCheck = 0;
    let prefetchRunning = false;
    let prefetchedWorker: ServiceWorker | null = null;
    let prefetchedRevision = -1;

    const activeEditor = () => Boolean(document.querySelector(
      "input:focus,textarea:focus,select:focus,[contenteditable='true']:focus",
    ));
    const safeForMaintenance = () => !disposed && !isPwaAdActive() &&
      !walletModalRef.current && !handoffPending &&
      !document.querySelector('[data-modal-reference-layout="deposit"][data-modal-portal="body"]') &&
      queryClient.isMutating() === 0 && !activeEditor();
    // A click requests manual maintenance; it must not trigger the
    // six-second delay reserved for automatic worker activation.
    const safeForUpgrade = () =>
      !isPwaMaintenancePending() && safeForMaintenance() && Date.now() - lastActivityAt >= 6000;
    const safeToReload = () => safeForUpgrade() && navigator.onLine &&
      document.visibilityState === "visible";
    const onSafetyCheck = (event: MessageEvent) => {
      if (event.data?.type !== "EFHC_PWA_CLIENT_SAFE") return;
      event.ports?.[0]?.postMessage({
        safe:event.data?.purpose === "maintenance"
          ? safeForMaintenance() : safeForUpgrade(),
      });
    };
    const reloadWhenSafe = () => {
      if (!refreshPending || !safeToReload()) return;
      refreshPending = false;
      location.reload();
    };
    const markActivity = () => {lastActivityAt = Date.now();};
    const markBlur = () => {
      if (walletModalRef.current) handoffPending = true;
      markActivity();
    };
    const markFocus = () => {
      handoffPending = false;
      markActivity();
    };
    const checkForUpdate = () => {
      if (disposed || !registration) return;
      // Discovery is coalesced; the existing native activation below still
      // requires an affirmative idle response from every scoped client.
      void requestPwaUpdate();
    };
    const activateWhenSafe = () => {
      const waiting = registration?.waiting;
      if (!waiting || !safeToReload() || checkingActivation ||
          Date.now() - lastActivationCheck < 5000) return;
      checkingActivation = true;
      lastActivationCheck = Date.now();
      const channel = new MessageChannel();
      let finished = false;
      const finish = (safe: boolean) => {
        if (finished) return;
        finished = true;
        window.clearTimeout(timeout);
        channel.port1.close();
        checkingActivation = false;
        if (safe && !disposed && registration?.waiting === waiting &&
            safeToReload()) {
          // Serwist owns activation through its native SKIP_WAITING handler.
          waiting.postMessage({type:"SKIP_WAITING"});
        }
      };
      const timeout = window.setTimeout(() => finish(false), 4500);
      channel.port1.onmessage = event => finish(event.data?.safe === true);
      try {
        waiting.postMessage({type:"EFHC_PWA_CHECK_CLIENTS"},[channel.port2]);
      } catch { finish(false); }
    };
    const onControllerChange = () => {
      const controller = navigator.serviceWorker.controller;
      if (oldController && controller && oldController !== controller) {
        refreshPending = true;
        reloadWhenSafe();
      }
      oldController = controller;
      void nativePrefetch();
    };
    const nativePrefetch = async () => {
      if (disposed || prefetchRunning || isPwaMaintenancePending() ||
          !navigator.onLine || document.visibilityState !== "visible") return;
      const revision = getPwaPublicCacheRevision();
      const active = navigator.serviceWorker.controller;
      if (!active || !registration || registration.active !== active ||
          registration.waiting || registration.installing ||
          (prefetchedWorker === active && prefetchedRevision === revision)) return;
      prefetchRunning = true;
      try {
        // The final Pages manifest, not an EFHC runtime queue, enumerates
        // public exported resources. Serwist handles these URLs natively.
        const response = await fetch(`${base}/pwa-build.json`, {cache:"no-store"});
        if (!response.ok) return;
        const manifest = await response.json() as {
          build_id?: unknown; precache_deferred?: unknown; precache_critical?: unknown;
        };
        // A previously installed tab may still have an older active worker
        // while Pages already serves a successor manifest. Never send the
        // successor URL list into a predecessor's precache controller.
        const documentBuild = document.querySelector<HTMLMetaElement>(
          'meta[name="efhc-build-id"]',
        )?.content;
        if (!documentBuild || manifest.build_id !== documentBuild ||
            disposed || isPwaMaintenancePending() ||
            getPwaPublicCacheRevision() !== revision ||
            navigator.serviceWorker.controller !== active ||
            registration?.active !== active ||
            registration?.waiting || registration?.installing) return;
        const deferred = Array.isArray(manifest.precache_deferred) ? manifest.precache_deferred : [];
        const offlinePages = Array.isArray(manifest.precache_critical)
          ? manifest.precache_critical.filter((value: unknown) =>
              typeof value === "string" && value.endsWith(".html"))
          : [];
        // Fresh online mounts may restore manually removed pages via
        // Serwist's native precache strategy and build-pinned HTML integrity.
        const urlsToCache = [...new Set([...deferred, ...offlinePages])]
          .filter((value): value is string => typeof value === "string")
          .filter(value => value.startsWith(scope) &&
            !/\/(?:api|auth|wallet|connect|tonconnect)(?:\/|$)/i.test(value));
        if (!urlsToCache.length) return;
        active.postMessage({type:"CACHE_URLS",payload:{urlsToCache}});
        prefetchedWorker = active;
        prefetchedRevision = revision;
      } catch {
        // Retry at the next online/foreground navigation, not a polling loop.
      } finally {
        prefetchRunning = false;
      }
    };

    navigator.serviceWorker.addEventListener("controllerchange", onControllerChange);
    navigator.serviceWorker.addEventListener("message", onSafetyCheck);
    for (const event of ["pointerdown", "keydown", "touchstart"])
      document.addEventListener(event,markActivity,{passive:true});
    let telegramActivationSource: ReturnType<typeof getTelegramWebApp> = null;
    const onResume = () => {
      if (disposed) return;
      bindTelegramActivation();
      checkForUpdate();
      activateWhenSafe();
      reloadWhenSafe();
      void nativePrefetch();
    };
    const onRouteComplete = () => { void nativePrefetch(); };
    Router.events.on("routeChangeComplete", onRouteComplete);
    const bindTelegramActivation = () => {
      const telegram = getTelegramWebApp();
      if (typeof telegram?.onEvent !== "function" || telegramActivationSource === telegram) return;
      try {
        if (typeof telegram.isVersionAtLeast === "function" && !telegram.isVersionAtLeast("8.0")) return;
        telegram.onEvent("activated",onResume);
        telegramActivationSource?.offEvent?.("activated",onResume);
        telegramActivationSource = telegram;
      } catch { /* Browser and older Telegram versions retain normal events. */ }
    };
    const onFocus = () => {
      markFocus();
      onResume();
    };
    window.addEventListener("blur",markBlur);
    window.addEventListener("focus",onFocus);
    window.addEventListener("pageshow",onResume);
    window.addEventListener("online",onResume);
    // Telegram's script is async and can become available after React mounts.
    window.addEventListener("load",bindTelegramActivation);
    document.addEventListener("resume",onResume);
    document.addEventListener("visibilitychange",onResume);
    bindTelegramActivation();
    const updateInterval = window.setInterval(checkForUpdate,15*60*1000);
    const idleInterval = window.setInterval(() => {
      activateWhenSafe();
      reloadWhenSafe();
    },1000);

    void navigator.serviceWorker.register(`${base}/sw.js`,{
      scope,updateViaCache:"none",
    }).then(result => {
      if (disposed) return;
      registration = result;
      checkForUpdate();
      void nativePrefetch();
    }).catch(error => {
      console.warn("EFHC_PWA_REGISTRATION_FAILED",error);
    });

    return () => {
      disposed = true;
      Router.events.off("routeChangeComplete", onRouteComplete);
      window.clearInterval(updateInterval);
      window.clearInterval(idleInterval);
      navigator.serviceWorker.removeEventListener("controllerchange",onControllerChange);
      navigator.serviceWorker.removeEventListener("message",onSafetyCheck);
      for (const event of ["pointerdown", "keydown", "touchstart"])
        document.removeEventListener(event,markActivity);
      window.removeEventListener("blur",markBlur);
      window.removeEventListener("focus",onFocus);
      window.removeEventListener("pageshow",onResume);
      window.removeEventListener("online",onResume);
      window.removeEventListener("load",bindTelegramActivation);
      document.removeEventListener("resume",onResume);
      document.removeEventListener("visibilitychange",onResume);
      try { telegramActivationSource?.offEvent?.("activated",onResume); } catch { /* SDK optional. */ }
    };
  }, [props.enabled,queryClient]);

  // No cache overlays or technical popup: Serwist owns update and caching.
  void props.headless;
  void props.t;
  return null;
}
