import { useAuthSessionController, useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import {cachedAdminView,getAdminViewEpoch} from "../lib/adminViewState";
import {getAuthSessionRevision} from "../lib/auth-session";
import { useCallback } from "react";
import { adminLinkedKeys } from "../lib/adminReadCache";
import { FAST_READ_MS } from "../lib/queryClient";
import { ADMIN_REPORTS_OVERVIEW_PATH, ADMIN_HUB_LINKS_PATH, ADMIN_SALE_PACKAGES_PATH, ADMIN_TASKS_PATH } from "../lib/api/generated/adminSeams";
import {
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";

import type {
  ApiRequestOptions,
  HttpMethod,
} from "../lib/api";
import {
  adminLinkedRequest,
  readAdminDisplay,
  type AdminLinkedRequest,
} from "../services/adminLinked.service";

export { adminLinkedKeys };

export function useAdminLinkedTransport() {
  const queryClient = useQueryClient();
  const auth = useAuthSessionController();
  const displayOwner=useAuthOwnerGlobalId();
  const cacheOwner = auth.context?.global_id ?? (cachedAdminView(displayOwner)?displayOwner:null) ?? null;
  const sessionRevision = getAuthSessionRevision();
  const adminViewEpoch = getAdminViewEpoch();
  const { mutateAsync } = useMutation({
    mutationFn: (request: AdminLinkedRequest) =>
      adminLinkedRequest<unknown>(request),
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        predicate: query => ["admin-linked", "syncSnapshot", "panels", "exchangePreview", "ranks", "profile", "browser-shop"].includes(String(query.queryKey[0])),
      });
    },
  });

  return useCallback(
    async function linkedRequest<T>(
      path: string,
      method: HttpMethod,
      options: ApiRequestOptions = {},
      readMode: "page" | "fresh" | "display-refresh" = "fresh",
    ): Promise<T> {
      if (method === "GET") {
        // Only the explicitly classified display snapshot is reusable. Access,
        // pre-command reads and requests with custom options retain live reads.
        const displayPath = path === ADMIN_REPORTS_OVERVIEW_PATH
          || path === ADMIN_HUB_LINKS_PATH
          || path === ADMIN_SALE_PACKAGES_PATH
          // The task list is also used to check duplicates before creation.
          // Default fresh calls must not join an in-flight page display read.
          || (readMode !== "fresh" && (
            path.startsWith(ADMIN_TASKS_PATH + "?")
            || /^\/admin\/users\/\d{10}\/history\?/.test(path)
            || path.startsWith("/admin/referrals/summary?")
            || path.startsWith("/admin/panels/?")
            || path.startsWith("/admin/withdrawals?")
            || /^\/admin\/reports\/(bank|deposits|panels|users|withdrawals)\?/.test(path)
            || path === "/admin/observability/summary"
          ));
        const confirmedDisplay = displayPath
          && Object.keys(options).length === 0
          && Boolean(cacheOwner)
          && cachedAdminView(cacheOwner) === "allowed"
          && sessionRevision === getAuthSessionRevision()
          && adminViewEpoch === getAdminViewEpoch();
        const queryKey = [...adminLinkedKeys.request(path), cacheOwner, sessionRevision, adminViewEpoch,
          ...(confirmedDisplay ? ["confirmed-display"] : [])];
        return await readAdminDisplay(cacheOwner, path, () => queryClient.fetchQuery({
          queryKey,
          queryFn: () => adminLinkedRequest<T>({
            path,
            method,
            options,
          }),
          staleTime: confirmedDisplay && readMode === "page" ? FAST_READ_MS : 0,
        }));
      }

      return await mutateAsync({
        path,
        method,
        options,
      }) as T;
    },
    [mutateAsync, queryClient, cacheOwner, sessionRevision, adminViewEpoch],
  );
}
