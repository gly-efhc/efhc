import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import {
  claimTask,
  getMyTasks,
  getTaskEarnings,
  getTasksCatalog,
  selectTaskCatalog,
  selectMyTasks,
  selectTaskEarnings,
  type ClaimTaskResponse,
} from "../services/tasks.service";
import type { GlobalId } from "../types/identity";
import { queryKeys } from "./queryKeys";

async function invalidateTaskState(
  queryClient: ReturnType<typeof useQueryClient>,
  globalId: GlobalId | null,
): Promise<void> {
  // A confirmed reward is not a failed claim if any follow-up read fails.
  await Promise.allSettled([
    queryClient.invalidateQueries({
      queryKey: queryKeys.tasks.mine(globalId),
    }),
    queryClient.invalidateQueries({
      queryKey: queryKeys.snapshot.current(globalId),
    }),
    queryClient.invalidateQueries({
      queryKey: queryKeys.tasks.earnings(globalId),
    }),
    queryClient.invalidateQueries({
      queryKey: queryKeys.account.current(globalId),
      refetchType: "active",
    }),
  ]);
}

export function useTasksCatalog() {
  return useQuery({
    queryKey: queryKeys.tasks.catalog,
    enabled: true,
    queryFn: getTasksCatalog,
    select: selectTaskCatalog,
  });
}

export function useTaskEarnings() {
  const globalId = useAuthOwnerGlobalId();
  return useQuery({
    queryKey: queryKeys.tasks.earnings(globalId),
    enabled: Boolean(globalId),
    queryFn: getTaskEarnings,
    select: selectTaskEarnings,
  });
}

export function useMyTasks() {
  const globalId = useAuthOwnerGlobalId();
  return useQuery({
    queryKey: queryKeys.tasks.mine(globalId),
    enabled: Boolean(globalId),
    queryFn: getMyTasks,
    select: selectMyTasks,
  });
}

export function useClaimTask(onConfirmed?: (result: ClaimTaskResponse) => void) {
  const globalId = useAuthOwnerGlobalId();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: claimTask,
    onSuccess: async (result) => {
      // The canonical POST is already confirmed. Notify the initiated UI before
      // the existing read refresh, which can still take time or fail.
      try { onConfirmed?.(result); } catch { /* UI callback cannot reverse a confirmed payment. */ }
      await invalidateTaskState(queryClient, globalId);
    },
  });
}

export function useRefreshTaskState() {
  const globalId = useAuthOwnerGlobalId();
  const queryClient = useQueryClient();
  return async (): Promise<void> => {
    await invalidateTaskState(queryClient, globalId);
  };
}
