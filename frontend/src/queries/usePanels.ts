import { pageEntryOptions } from "../lib/queryClient";
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import {
  activatePanel,
  getPanelsPage,
  getPanelsSummary,
  type PanelTab,
} from "../services/panels.service";
import { queryKeys } from "./queryKeys";
import { refreshConfirmedSnapshot } from "./refreshConfirmedSnapshot";

export function usePanelsSummary(energyPageActive = true) {
  const globalId = useAuthOwnerGlobalId();
  return useQuery({
    queryKey: queryKeys.panels.summary(globalId),
    enabled: Boolean(globalId) && energyPageActive,
    queryFn: getPanelsSummary,
  });
}

export function usePanelsList(
  tab: PanelTab,
  sortDirection: "oldest" | "newest" = "oldest",
) {
  const globalId = useAuthOwnerGlobalId();
  return useInfiniteQuery({
    queryKey: [...queryKeys.panels.list(globalId, tab), sortDirection],
    ...pageEntryOptions(Boolean(globalId)),
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) => getPanelsPage({ tab, cursor: pageParam, signal }),
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
  });
}

export function usePanelActivation() {
  const globalId = useAuthOwnerGlobalId();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: activatePanel,
    onSuccess: async () => {
      // Payment already committed on the server. A secondary read failure must
      // not appear as a failed purchase and must never trigger a new payment.
      if (!globalId) return;
      await Promise.allSettled([
        refreshConfirmedSnapshot(queryClient, globalId),
        queryClient.invalidateQueries({
          queryKey: queryKeys.account.current(globalId),
          exact: true,
          refetchType: "all",
        }),
        // The same prefix already covers summary and every portfolio list.
        // Inactive lists become stale; only displayed resources read now.
        queryClient.invalidateQueries({
          queryKey: queryKeys.panels.all(globalId),
          refetchType: "active",
        }),
        queryClient.invalidateQueries({
          queryKey: queryKeys.profile.unifiedHistory(globalId),
          exact: true,
        }),
      ]);
    },
  });
}
