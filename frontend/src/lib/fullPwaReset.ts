import type { QueryClient } from "@tanstack/react-query";
import { appBasePath } from "./appBasePath";
import { isAdminRecentUsersStorageKey } from "./adminRecentUsers";
import { clearDownloadedDisplaySnapshots } from "./clearDownloadedDisplaySnapshots";
import { currentUserDataOwner } from "./userDataCache";
import { resolvedDisplayOwner } from "./displayOwner";
import { resetSettings, saveSettings } from "./settings";
import { AUTH_SESSION_STORAGE_KEY } from "./auth-session";
import { DEMO_SCOPE_STORAGE_KEY, GUEST_RESUME_STORAGE_KEY } from "../demo/session";

// Global ID alone is not authentication. Keep its existing server-issued proof,
// never copy it into a URL, log, cache or another storage scope.
const LOCAL_IDENTITY = new Set<string>([GUEST_RESUME_STORAGE_KEY]);
const SESSION_IDENTITY = new Set<string>([AUTH_SESSION_STORAGE_KEY, DEMO_SCOPE_STORAGE_KEY, "efhc:resolved-display-owner"]);
const appKey = (key: string) => /^efhc(?:[._:-]|$)/i.test(key);
const keys = (storage: Storage): string[] =>
  Array.from({length:storage.length}, (_,i) => storage.key(i)).filter((key): key is string => key !== null);

export function assertNoUnresolvedResetOperation(local: Storage, session: Storage): void {
  if (keys(session).some(key => key.startsWith("efhc:panel-purchase:pending:") && session.getItem(key)) ||
      keys(local).some(key => key.startsWith("efhc.shop.request.") &&
        !key.endsWith(".salt") && local.getItem(key))) {
    throw Error("EFHC_RESET_PENDING_PAYMENT");
  }
  // All existing generations of payout recovery records are safety fences.
  for (const key of keys(local).filter(key => key.startsWith("efhc.admin.withdraw.payout-attempt."))) {
    const parsed: unknown = JSON.parse(local.getItem(key) || "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || Object.keys(parsed).length) {
      throw Error("EFHC_RESET_PENDING_PAYOUT");
    }
  }
}

// Independent owner-scoped durable records of other users on this origin are
// not the active account's state. Do not delete them or foreign applications.
export function clearEfHcResetStorage(local: Storage, session: Storage, owner: string | null): void {
  assertNoUnresolvedResetOperation(local, session);
  for (const key of keys(local)) {
    const ownerSuffix = /[:.]([0-9]{10})$/.exec(key)?.[1];
    if (appKey(key) && !LOCAL_IDENTITY.has(key) && !isAdminRecentUsersStorageKey(key) && (!ownerSuffix || ownerSuffix === owner)) local.removeItem(key);
  }
  for (const key of keys(session)) {
    if (appKey(key) && !SESSION_IDENTITY.has(key)) session.removeItem(key);
  }
}

/** One-shot, explicit OWNER reset. No periodic cache manager, logout, DB
 * mutation or synthetic authority. The scoped worker verifies the online
 * release and exclusively owns the public CacheStorage purge. */
export async function resetEfHcApplication(queryClient: QueryClient): Promise<void> {
  if (!navigator.serviceWorker?.controller) throw Error("EFHC_RESET_UNAVAILABLE");
  if (queryClient.isMutating() !== 0) throw Error("EFHC_RESET_PENDING_MUTATION");
  const scope = new URL((appBasePath() || "") + "/", location.origin);
  const registration = await navigator.serviceWorker.getRegistration(scope.href);
  const active = navigator.serviceWorker.controller;
  if (!active || registration?.scope !== scope.href || registration.active !== active ||
      active.scriptURL !== new URL("sw.js", scope).href) throw Error("EFHC_RESET_UNAVAILABLE");
  const owner = currentUserDataOwner() || resolvedDisplayOwner();
  assertNoUnresolvedResetOperation(window.localStorage, window.sessionStorage);
  const nonce = Array.from(crypto.getRandomValues(new Uint8Array(16)), value => value.toString(16).padStart(2,"0")).join("");
  const result = await new Promise<{status?: string}>((resolve,reject) => {
    const channel = new MessageChannel();
    let finished = false;
    const finish = (reply: {status?: string} | null) => {
      if (finished) return;
      finished = true;
      clearTimeout(timeout);
      channel.port1.close();
      if (reply) resolve(reply);
      else reject(Error("EFHC_RESET_TIMEOUT"));
    };
    const timeout = window.setTimeout(() => finish(null), 10000);
    channel.port1.onmessage = event => finish(event.data);
    try {active.postMessage({type:"EFHC_PWA_FULL_RESET",nonce},[channel.port2]);}
    catch {finish(null);}
  });
  const resetErrors: Record<string, string> = {
    "other-window": "EFHC_RESET_OTHER_WINDOW",
    installing: "EFHC_RESET_INSTALLING",
    busy: "EFHC_RESET_BUSY",
    "release-check": "EFHC_RESET_RELEASE_CHECK",
  };
  if (result.status !== "reset-ready") throw Error(
    resetErrors[result.status ?? ""] ?? "EFHC_RESET_NOT_READY",
  );
  // Do not cancel mutations or erase their recovery fences. Only read caches.
  await queryClient.cancelQueries(undefined,{silent:true,revert:false});
  await clearDownloadedDisplaySnapshots(queryClient);
  clearEfHcResetStorage(window.localStorage, window.sessionStorage, owner);
  // Fresh defaults, not the prior preference snapshot. Also fence old Telegram
  // CloudStorage preferences from being restored on the first new document.
  saveSettings(resetSettings());
  if (!(await registration.unregister())) throw Error("EFHC_RESET_UNREGISTER_FAILED");
  scope.searchParams.set("efhc-reset",nonce);
  location.replace(scope.href);
}
