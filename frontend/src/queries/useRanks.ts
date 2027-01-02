import { useCallback } from "react";
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import {
  getMyRankWithTop,
  getRankContext,
  getRankTopPage,
} from "../services/ranks.service";
import { queryKeys } from "./queryKeys";
import { discardRankTopSnapshot } from "../lib/userDataCache";

export function useMyRankWithTop(_globalId: string | null) {
  const globalId = useAuthOwnerGlobalId();
  return useQuery({
    queryKey: queryKeys.ranks.myPlusTop(globalId),
    enabled: Boolean(globalId),
    queryFn: ({ signal }) => getMyRankWithTop(signal),
  });
}

export function useRankTopPages(
  _globalId: string | null,
  firstCursor: string | null | undefined,
  manualPaging = false,
) {
  const globalId = useAuthOwnerGlobalId();
  return useInfiniteQuery({
    queryKey: queryKeys.ranks.top(globalId),
    enabled: Boolean(manualPaging && firstCursor && globalId),
    initialPageParam: firstCursor ?? null,
    queryFn: ({ pageParam, signal }) => {
      if (!pageParam) {
        return Promise.resolve({
          snapshot_at: "",
          items: [],
          next_cursor: null,
        });
      }
      return getRankTopPage({ cursor: pageParam, signal });
    },
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
  });
}

export function useRankContext() {
  const globalId = useAuthOwnerGlobalId();
  return useMutation({
    mutationFn: () => getRankContext(),
  });
}

export function useRefreshRanks(_globalId: string | null) {
  const globalId = useAuthOwnerGlobalId();
  const queryClient = useQueryClient();
  return useCallback(async (refreshContext?: () => Promise<void>) => {
    if (!globalId) return;
    const summaryKey = queryKeys.ranks.myPlusTop(globalId);
    const pagesKey = queryKeys.ranks.top(globalId);
    // Do not replay pagination cursors from the previous ranking epoch.
    await Promise.all([
      queryClient.cancelQueries({ queryKey: summaryKey, exact: true }),
      queryClient.cancelQueries({ queryKey: pagesKey, exact: true }),
    ]);
    await queryClient.fetchQuery({
      queryKey: summaryKey,
      queryFn: ({ signal }) => getMyRankWithTop(signal),
      staleTime: 0,
    });
    discardRankTopSnapshot(queryClient, globalId);
    if (refreshContext) await refreshContext();
  }, [globalId, queryClient]);
}
