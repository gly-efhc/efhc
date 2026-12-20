import React, { useEffect, useState } from "react";
import { probeAppReachability } from "../lib/appReachability";
import { getTelegramWebApp } from "../lib/telegram";

export function NetworkStatus({ t }: { t: (key: string) => string }) {
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    let disposed = false;
    let revision = 0;
    let telegram: ReturnType<typeof getTelegramWebApp> = null;
    const sync = () => {
      const current = ++revision;
      if (navigator.onLine) {
        setOffline(false);
        return;
      }
      // Android WebView can report a stale offline hint after a native transition.
      void probeAppReachability().then(reachable => {
        if (!disposed && current === revision) setOffline(!reachable && !navigator.onLine);
      });
    };
    const bindAndSync = () => {
      const next = getTelegramWebApp();
      if (next !== telegram) {
        try { telegram?.offEvent?.("activated", sync); } catch { /* Optional SDK. */ }
        telegram = next;
        try { telegram?.onEvent?.("activated", sync); } catch { /* Optional SDK. */ }
      }
      sync();
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") bindAndSync();
    };
    bindAndSync();
    window.addEventListener("online", sync);
    window.addEventListener("offline", sync);
    window.addEventListener("focus", bindAndSync);
    window.addEventListener("pageshow", bindAndSync);
    window.addEventListener("load", bindAndSync);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      disposed = true;
      try { telegram?.offEvent?.("activated", sync); } catch { /* Optional SDK. */ }
      window.removeEventListener("online", sync);
      window.removeEventListener("offline", sync);
      window.removeEventListener("focus", bindAndSync);
      window.removeEventListener("pageshow", bindAndSync);
      window.removeEventListener("load", bindAndSync);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);
  if (!offline) return null;
  return (
    <div className="efhc-network-status" role="status" aria-live="polite">
      {t("common.offline")}
    </div>
  );
}
