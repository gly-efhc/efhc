import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { readExchangeD8 } from "../lib/exchangeAmounts";
import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import {
  convertExchange,
  getExchangePreview,
} from "../services/exchange.service";
import { queryKeys } from "./queryKeys";
import type { SyncSnapshot } from "../services/snapshot.service";
import { refreshConfirmedSnapshot } from "./refreshConfirmedSnapshot";

export function useExchangePreview(enabled = true) {
  const globalId = useAuthOwnerGlobalId();
  return useQuery({
    queryKey: queryKeys.exchange.preview(globalId),
    enabled: Boolean(globalId) && enabled,
    queryFn: getExchangePreview,
    // One server-confirmed available_kwh source for Energy and Exchange.
  });
}

export function useExchangeConvert() {
  const globalId = useAuthOwnerGlobalId();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (args: Parameters<typeof convertExchange>[0] & { onConfirmed?: () => void }) =>
      convertExchange(args),
    onSuccess: async (receipt, variables) => {
      // Clear the submitted draft before publishing the reduced balance.
      try {
        variables.onConfirmed?.();
      } catch {
        // UI draft storage must not turn a committed exchange into a failed POST.
      }
      // The exchange has already committed: never report a successful
      // financial operation as failed because its display refresh failed.
      const snapshotKey = queryKeys.snapshot.current(globalId);
      if (globalId && readExchangeD8(receipt.new__main__balance) !== null &&
          readExchangeD8(receipt.new_available_kwh) !== null) {
        try {
          // Stop any pre-commit snapshot from overwriting the confirmed credit.
          await queryClient.cancelQueries({ queryKey: snapshotKey });
          queryClient.setQueryData<SyncSnapshot>(snapshotKey, (previous) => {
            if (!previous || previous.profile.global_id !== globalId) {
              return previous;
            }
            // The conversion receipt contains authoritative new balances.
            return {
              ...previous,
              profile: {
                ...previous.profile,
                main_balance: receipt.new__main__balance,
                available_kwh: receipt.new_available_kwh,
              },
            };
          });
        } catch {
          // A failed display-cache update cannot undo the committed exchange.
        }
      }

      if (!globalId) return;
      await Promise.allSettled([
        queryClient.invalidateQueries({
          queryKey: queryKeys.exchange.preview(globalId),
          exact: true,
        }),
        queryClient.invalidateQueries({
          queryKey: queryKeys.account.current(globalId),
          exact: true,
          refetchType: "all",
        }),
        refreshConfirmedSnapshot(queryClient, globalId),
        queryClient.invalidateQueries({
          queryKey: queryKeys.profile.unifiedHistory(globalId),
          exact: true,
        }),
      ]);
    },
  });
}
