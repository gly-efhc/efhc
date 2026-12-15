/** One visit marker on an existing authenticated request, never a timer or fetch. */
import type { HttpMethod } from "../lib/api";

let pending = 1;
let completed = 0;
let inFlight = 0;
let wasHidden = false;
let lastSessionRevision: number | undefined;

if (typeof document !== "undefined") {
  wasHidden = document.visibilityState === "hidden";
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      wasHidden = true;
    } else if (wasHidden) {
      wasHidden = false;
      pending += 1;
    }
  });
}

// These exact routes use the native authenticated owner dependency.
const ownerReads = new Set([
  "/auth/session", "/user/me", "/user/me/panels-summary",
  "/ranks/my-plus-top/me", "/ranks/top/me",
]);

export function claimAppVisit(path: string, method: HttpMethod, authenticated: boolean, sessionRevision: number) {
  if (authenticated && lastSessionRevision !== sessionRevision) {
    lastSessionRevision = sessionRevision;
    pending += 1;
  }
  const route = path.split("?")[0].replace(/^\/api\//, "/");
  const eligible = (method === "GET" && ownerReads.has(route)) ||
    (method === "POST" && route === "/sync/me");
  if (typeof document === "undefined" || document.visibilityState === "hidden" ||
      !authenticated || !eligible || pending === completed || inFlight !== 0) {
    return { path, complete: (_success: boolean) => undefined };
  }
  const claimed = pending;
  inFlight = claimed;
  return {
    path: path + (path.includes("?") ? "&" : "?") + "app_visit=true",
    complete(success: boolean) {
      if (inFlight !== claimed) return;
      if (success) completed = claimed;
      inFlight = 0;
    },
  };
}
