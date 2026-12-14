import type { QueryClient } from "@tanstack/react-query";
import { getAuthSessionRevision } from "../lib/auth-session";
import { fetchSyncSnapshot } from "../services/snapshot.service";
import type { GlobalId } from "../types/identity";
import { queryKeys } from "./queryKeys";

/** A committed operation needs one authoritative snapshot, even when no
 * page currently observes it. Use the existing owner-keyed QueryClient;
 * never refetch the same key and then issue a second independent request. */
export async function refreshConfirmedSnapshot(client: QueryClient, owner: GlobalId | null): Promise<void> {
  if (!owner) return;
  const key = queryKeys.snapshot.current(owner);
  const revision = getAuthSessionRevision();
  try {
    // A pre-commit response must not replace post-commit financial truth.
    await client.cancelQueries({queryKey: key, exact: true});
    if (revision !== getAuthSessionRevision()) return;
    await client.fetchQuery({
      queryKey: key,
      staleTime: 0,
      retry: 0,
      queryFn: async ({signal}) => {
        const started = getAuthSessionRevision();
        const confirmed = await fetchSyncSnapshot(signal);
        if (started !== getAuthSessionRevision() || confirmed.profile.global_id !== owner) {
          throw new Error("SNAPSHOT_OWNER_MISMATCH");
        }
        return confirmed;
      },
    });
  } catch {
    // The payment is already committed. Preserve the last valid data and
    // allow ordinary reconciliation on a later page entry; never replay it.
    if (revision === getAuthSessionRevision()) {
      try { await client.invalidateQueries({queryKey: key, exact: true, refetchType: "none"}); }
      catch { /* Nonfinancial invalidation is best effort. */ }
    }
  }
}
