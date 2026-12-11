/** EFHC owns the empty host only. The official SDK owns its children and layout. */
export const OFFICIAL_WALLET_ROOT_ID = "efhc-wallet-overlay-root";

/** Use standard focus and accessibility semantics, not SDK-private DOM attributes.
 * The transaction-result dialog can remain open after the send promise resolves.
 * Exclude closing/inert dialogs without interfering with their animation.
 */
export function officialWalletOwnsInteraction(doc: Document): boolean {
  const root = doc.getElementById(OFFICIAL_WALLET_ROOT_ID);
  if (!root) return false;
  if (root.contains(doc.activeElement)) return true;
  return Array.from(root.querySelectorAll<HTMLElement>('[role="dialog"][aria-modal="true"]'))
    .some(dialog => !dialog.closest('[inert], [hidden], [aria-hidden="true"]')
      && dialog.getClientRects().length > 0);
}
