import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef } from "react";
import { useRouter } from "next/router";

import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import { queryKeys } from "../queries/queryKeys";
import { rememberFirstCountryHint } from "../lib/preferredCountry";
import { emptyOwnerSnapshot } from "../lib/browserFallback";
import { activateUserDataOwner } from "../lib/queryClient";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../lib/auth-session";
import {
  fetchSyncSnapshot,
  type SyncSnapshot,
} from "../services/snapshot.service";

export type { SyncSnapshot } from "../services/snapshot.service";

export type SnapshotStatus = "idle" | "loading" | "success" | "error";
const useBeforePaintEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

export function useSnapshot() {
  const router = useRouter();
  const globalId = useAuthOwnerGlobalId();
  const client = useQueryClient();
  const verified = useRef<{ owner: string; sessionRevision: number; readId: number } | null>(null);
  const readId = useRef(0);
  const admin = router.pathname === "/admin" || router.pathname.startsWith("/admin/");
  useBeforePaintEffect(() => { activateUserDataOwner(client, globalId, admin); }, [client, globalId, admin]);
  const q = useQuery({
    queryKey: queryKeys.snapshot.current(globalId),
    enabled: Boolean(globalId),
    // Persisted snapshots are an offline display fallback, not proof that
    // today's financial or energy values have been checked with the server.
    queryFn: async ({signal}) => {
      const sessionRevision = getAuthSessionRevision();
      const authorization = getAuthAuthorizationHeader();
      let countryHint: string | null = null;
      const result = await fetchSyncSnapshot(signal, (value) => { countryHint = value; });
      if (result.profile.global_id !== globalId) throw new Error("SNAPSHOT_OWNER_MISMATCH");
      if (globalId && !signal.aborted && authorization &&
          sessionRevision === getAuthSessionRevision() && authorization === getAuthAuthorizationHeader()) {
        verified.current = { owner: globalId, sessionRevision, readId: ++readId.current };
      }
      if (globalId && !signal.aborted && !admin) rememberFirstCountryHint(globalId, countryHint);
      return result;
    },
  });
  const status: SnapshotStatus = q.data
    ? "success"
    : !globalId
      ? "idle"
      : q.isError
        ? "error"
        : "loading";

  const refresh = () => {
    // The global Refresh action must also update the available-kWh preview
    // shared by Energy and Exchange, not only the lifetime snapshot.
    if (globalId) {
      // Header and profile balances have a separate signed source of truth.
      // Refresh both read-only resources without replaying financial commands.
      void client.invalidateQueries({
        queryKey: queryKeys.account.current(globalId),
        refetchType: "active",
      });
      void client.invalidateQueries({
        queryKey: queryKeys.exchange.preview(globalId),
        refetchType: "active",
      });
    }
    return q.refetch();
  };

  return {
    snap: q.data && q.data.profile.global_id === globalId ? q.data : globalId ? emptyOwnerSnapshot(globalId) : null,
    status,
    loading: status === "loading",
    refreshing: Boolean(q.data) && q.isFetching,
    error: q.isError,
    refresh,
    updatedAt: q.dataUpdatedAt,
    verifiedRead: verified.current && verified.current.owner === globalId &&
      verified.current.sessionRevision === getAuthSessionRevision() &&
      q.data?.profile.global_id === globalId && q.isSuccess && !q.isRefetchError
      ? verified.current : null,
  };
}
