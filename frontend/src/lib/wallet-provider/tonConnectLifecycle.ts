/** Official TON Connect observations only. Never use browser events to
 * settle, repeat or release a financial operation. No event payload, account,
 * address, signature or authentication data is logged or sent externally. */
export const TON_CONNECT_EVENTS = [
  "wallet-modal-opened", "selected-wallet", "wallet-preselected", "wallet-selected",
  "connection-started", "connection-initiated", "connection-link-generated",
  "connection-completed", "connection-error",
  "connection-restoring-started", "connection-restoring-completed", "connection-restoring-error",
  "disconnection", "transaction-sent-for-signature", "transaction-signed",
  "transaction-signing-failed", "sign-data-request-initiated",
  "sign-data-request-completed", "sign-data-request-failed",
] as const;
type EventName = typeof TON_CONNECT_EVENTS[number];
type ConnectionEnd = "cancelled" | "failed";
const lastObserved = new Map<EventName, number>();
const connectionEndListeners = new Set<(end: ConnectionEnd, connectedAddress?: string) => void>();

export function observeTonConnectLifecycle(target: EventTarget) {
  // UI and underlying SDK publish separate official prefixes. Record the
  // event kind only; overlapping observations replace one timestamp.
  const cleanups = TON_CONNECT_EVENTS.flatMap(name =>
    ["ton-connect-", "ton-connect-ui-"].map(prefix => {
      const eventName = prefix + name;
      const handle = () => { lastObserved.set(name, Date.now()); };
      target.addEventListener(eventName, handle);
      return () => target.removeEventListener(eventName, handle);
    }),
  );
  return () => { cleanups.forEach(cleanup => cleanup()); lastObserved.clear(); };
}

/** A read-only diagnostic view. Not financial evidence or a session credential. */
export function tonConnectLifecycleSnapshot(): ReadonlyMap<EventName, number> {
  return new Map(lastObserved);
}

export function subscribeTonConnectConnectionEnd(listener: (end: ConnectionEnd, connectedAddress?: string) => void) {
  connectionEndListeners.add(listener);
  return () => { connectionEndListeners.delete(listener); };
}

/** Only call for an explicit official connection error or action-cancelled close.
 * A wallet-selected close is a handoff, not a failure. */
export function publishTonConnectConnectionEnd(end: ConnectionEnd, connectedAddress?: string) {
  for (const listener of connectionEndListeners) listener(end, connectedAddress);
}
