import { isGlobalId, type GlobalId } from "../types/identity";

// Best-effort local invalidation only. No balance amounts or authorization
// tokens leave the current protected API. No queue, network, delivery ACK or retry.
const PREFIX = "efhc:shop-balance:";
const attempted = new Set<string>();
const remember = (set: Set<string>, key: string) => {
  set.add(key);
  if (set.size > 256) set.delete(set.values().next().value!);
};
const orderKey = (value: unknown): string | null => {
  const s = typeof value === "string" ? value
    : typeof value === "number" && Number.isSafeInteger(value) ? String(value)
    : "";
  return /^[1-9][0-9]{0,19}$/.test(s) ? s : null;
};

export function publishShopBalanceSignal(owner: unknown, confirmedOrderId: unknown): void {
  const order = orderKey(confirmedOrderId);
  if (typeof window === "undefined" || !isGlobalId(owner) || !order) return;
  const key = PREFIX + owner + ":" + order;
  if (attempted.has(key)) return;
  remember(attempted, key);
  try {
    if (window.sessionStorage.getItem(key) === "1") return;
    // Mark before attempting transport: a lost signal is not replayed.
    window.sessionStorage.setItem(key, "1");
  } catch { /* Best effort; in-memory duplicate guard remains. */ }
  let channel: BroadcastChannel | undefined;
  try {
    if (typeof window.BroadcastChannel !== "function") return;
    channel = new window.BroadcastChannel(PREFIX + owner);
    channel.postMessage({ type: "shop-payment-confirmed", order });
  } catch { /* Normal Smart Refresh remains the authority. No retry. */ }
  finally { try { channel?.close(); } catch { /* No retry. */ } }
}

export function subscribeShopBalanceSignal(
  owner: GlobalId,
  refresh: () => void,
  active: () => boolean,
): () => void {
  if (typeof window === "undefined" || !isGlobalId(owner)
      || typeof window.BroadcastChannel !== "function") return () => {};
  let channel: BroadcastChannel;
  try { channel = new window.BroadcastChannel(PREFIX + owner); }
  catch { return () => {}; }
  const seen = new Set<string>();
  let stopped = false;
  channel.onmessage = ({ data }: MessageEvent<unknown>) => {
    if (stopped || !data || typeof data !== "object") return;
    const message = data as { type?: unknown; order?: unknown };
    const order = orderKey(message.order);
    if (message.type !== "shop-payment-confirmed" || !order || seen.has(order)) return;
    remember(seen, order);
    if (active()) refresh();
  };
  return () => {
    stopped = true;
    channel.onmessage = null;
    try { channel.close(); } catch { /* No retry. */ }
  };
}
