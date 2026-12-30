import type { WalletView } from "./types";

function walletKey(value?: string | null): string {
  const key = (value || "").toLowerCase().replace(/[^a-z0-9]/g, "");
  return key === "mywallet" ? "mytonwallet" : key;
}

/** Presentation uses the SDK registry; the stored app identifier is not proof. */
export function walletPresentation(
  app: string | null | undefined,
  registry: readonly WalletView[],
): { name: string; imageUrl: string | null } {
  const key = walletKey(app);
  const entry = key ? registry.find(wallet =>
    wallet.adapterId === "tonconnect" &&
    (walletKey(wallet.appName) === key || walletKey(wallet.walletKey) === key),
  ) : undefined;
  return { name: entry?.name || "TON Connect", imageUrl: entry?.imageUrl || null };
}

/** Only shorten the rendered value; do not use it in a transaction or clipboard. */
export function shortWalletAddress(address: string): string {
  return address.length > 12 ? address.slice(0, 6) + "…" + address.slice(-6) : address;
}
