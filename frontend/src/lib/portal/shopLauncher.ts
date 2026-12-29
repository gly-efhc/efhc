import type {
  HubShopTruthResponse,
} from "../api/generated/economicUserSeams";

export const GETGEMS_EFHC_VIP_NFT_URL = "https://getgems.io/efhc-nft" as const;

// OWNER CANON: Telegram WebApp must leave Telegram for commerce; ordinary Web EFHC
// navigates to the same external Shop document in the current browser context.
export function openShopExternal(url: string) {
  if (typeof window === "undefined") return;
  const tg = (globalThis as any)?.Telegram?.WebApp;
  if (typeof tg?.openLink === "function") {
    tg.openLink(url);
    return;
  }
  window.location.assign(url);
}

// OWNER CANON: HUB VIP NFT always opens the official GetGems collection directly.
// No signed handoff, EFHC intermediate route, or Shop checkout may replace this link.
export function openVipNftExternal() {
  if (typeof window === "undefined") return;
  const tg = (globalThis as any)?.Telegram?.WebApp;
  if (typeof tg?.openLink === "function") {
    tg.openLink(GETGEMS_EFHC_VIP_NFT_URL);
    return;
  }
  window.open(GETGEMS_EFHC_VIP_NFT_URL, "_blank", "noopener,noreferrer");
}

export type ShopLauncherResult =
  | "wallet_sync_required"
  | "telegram_handoff_required"
  | "external_flow_unavailable"
  | "browser_shop_opened"
  | "vip_collection_opened";

export function getShopLauncherResult(
  truth: HubShopTruthResponse,
): ShopLauncherResult {
  const flow = truth.flow_truth;
  const primaryCta = String(flow?.primary_cta || "").trim();
  if (primaryCta === "sync_wallet") {
    return "wallet_sync_required";
  }
  if (primaryCta === "open_telegram_handoff") {
    return "telegram_handoff_required";
  }
  if (flow?.action_denied || primaryCta === "unavailable") {
    return "external_flow_unavailable";
  }
  return "browser_shop_opened";
}

type PreparedShopKey = { redirect_url: string; expires_at: string };

// Telegram ignores external-browser events more than one second after a tap.
// A small margin reserves time for the native bridge. The one-time grant stays
// exclusively in this entry's memory; it is consumed locally before dispatch.
export function createPreparedShopLauncher({
  issue, scope, now = Date.now, clock = () => performance.now(),
}: {
  issue: () => Promise<PreparedShopKey>;
  scope: () => string | null;
  now?: () => number;
  clock?: () => number;
}) {
  let activeScope: string | null = null;
  let prepared: PreparedShopKey | null = null;
  let pending: Promise<boolean> | null = null;

  function syncScope() {
    const next = scope();
    if (next !== activeScope) {
      activeScope = next;
      prepared = null;
      pending = null;
    }
    return next;
  }

  function usable(key: PreparedShopKey | null): key is PreparedShopKey {
    return Boolean(key && Date.parse(key.expires_at) > now() + 5000);
  }

  function prepare(): Promise<boolean> {
    const owner = syncScope();
    if (!owner) return Promise.resolve(false);
    if (usable(prepared)) return Promise.resolve(true);
    if (pending) return pending;
    const flight = issue().then(key => {
      if (syncScope() !== owner || pending !== flight) return false;
      if (!usable(key)) return false;
      prepared = key;
      return true;
    });
    pending = flight;
    const done = () => { if (pending === flight) pending = null; };
    void flight.then(done, done);
    return flight;
  }

  function take() {
    if (!syncScope() || !usable(prepared)) return null;
    const key = prepared;
    prepared = null;
    return key;
  }

  async function launch(open: (url: string) => void, gestureLimited: boolean): Promise<boolean> {
    const owner = syncScope();
    if (!owner) return false;
    const tapped = clock();
    const ready = take();
    if (ready) {
      open(ready.redirect_url); // Synchronous in the original click handler.
      return true;
    }
    if (!await prepare() || syncScope() !== owner) return false;
    // A slow response remains ready for a fresh tap, not a second POST.
    if (gestureLimited && clock() - tapped >= 800) return false;
    const key = take();
    if (!key) return false;
    open(key.redirect_url);
    return true;
  }

  return { prepare, launch };
}
