import type { QueryClient } from "@tanstack/react-query";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../lib/auth-session";
import type { GlobalId } from "../types/identity";
import { queryKeys } from "./queryKeys";

/** An observed server-side completion is a read-only signal, not a
 * balance amount or another financial command. Use the existing signed
 * account query; replace any pre-completion read before invalidating it.
 */
export async function refreshConfirmedAccountBalance(
  client: QueryClient,
  owner: GlobalId | null,
  revision: number,
  stillCurrent: () => boolean = () => true,
): Promise<void> {
  const current = () => revision === getAuthSessionRevision() &&
    Boolean(getAuthAuthorizationHeader()) && stillCurrent();
  if (!owner) return;
  const queryKey = queryKeys.account.current(owner);
  try {
    if (!current()) return;
    await client.cancelQueries({ queryKey, exact: true });
    if (!current()) return;
    await client.invalidateQueries({ queryKey, exact: true, refetchType: "active" });
  } catch {
    // The operation is not reversed by a failed display read. Preserve
    // last valid data; normal Smart Refresh owns later reconciliation.
  }
}
