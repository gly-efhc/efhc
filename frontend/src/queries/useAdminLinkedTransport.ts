import { useAuthSessionController, useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import {cachedAdminView,getAdminViewEpoch} from "../lib/adminViewState";
import {getAuthSessionRevision} from "../lib/auth-session";
import { useCallback } from "react";
import { adminLinkedKeys } from "../lib/adminReadCache";
import { FAST_READ_MS } from "../lib/queryClient";
import { ADMIN_BONUSES_PATH, ADMIN_LOGS_TRANSFERS_PATH, ADMIN_REPORTS_OVERVIEW_PATH, ADMIN_HUB_LINKS_PATH, ADMIN_SALE_PACKAGES_PATH, ADMIN_TASKS_PATH } from "../lib/api/generated/adminSeams";
import {
  useMutation,
  useQuery,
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

function useAdminReadContext() {
  const auth = useAuthSessionController();
  const displayOwner = useAuthOwnerGlobalId();
  const cacheOwner = auth.context?.global_id ?? (cachedAdminView(displayOwner) ? displayOwner : null);
  const sessionRevision = getAuthSessionRevision();
  const adminViewEpoch = getAdminViewEpoch();
  return { cacheOwner, sessionRevision, adminViewEpoch };
}

// Only these two display reads share first pages. Exports, pagination and
// pre-command checks still go through the live linked transport below.
export function useAdminFirstPage<T extends { ok: boolean; items: { global_id?: string | null }[] }>(
  endpoint: typeof ADMIN_LOGS_TRANSFERS_PATH | typeof ADMIN_BONUSES_PATH,
  filters: string,
  enabled: boolean,
  periodMs?: number,
) {
  const { cacheOwner, sessionRevision, adminViewEpoch } = useAdminReadContext();
  const confirmed = Boolean(cacheOwner && cachedAdminView(cacheOwner));
  const queryKey = [...adminLinkedKeys.request(endpoint), cacheOwner, sessionRevision, adminViewEpoch,
    confirmed, filters, periodMs ?? null] as const;
  return useQuery({
    queryKey,
    enabled: enabled && confirmed,
    staleTime: FAST_READ_MS,
    queryFn: async () => {
      if (!enabled || !cacheOwner || cachedAdminView(cacheOwner) !== "allowed" ||
          getAuthSessionRevision() !== sessionRevision || getAdminViewEpoch() !== adminViewEpoch) {
        throw new Error("ADMIN_READ_CONTEXT_CHANGED");
      }
      // Relative periods identify a resource. Pin the actual boundary for
      // subsequent offset pages and export of this particular snapshot.
      const params = new URLSearchParams(filters);
      if (periodMs) params.set("date_from", new Date(Date.now() - periodMs).toISOString());
      const path = endpoint + "?" + params;
      const subject = params.get("global_id");
      let received = false;
      const result = await readAdminDisplay(cacheOwner, path, async () => {
        const data = await adminLinkedRequest<T>({ path, method: "GET" });
        if (data?.ok !== true || !Array.isArray(data.items) ||
            (endpoint === ADMIN_BONUSES_PATH && (!("summary" in data) || !data.summary))) {
          throw new Error("ADMIN_INVALID_PAGE");
        }
        if (subject && data.items.some(item => String(item.global_id ?? "").trim() !== subject)) {
          throw new Error(endpoint === ADMIN_LOGS_TRANSFERS_PATH
            ? "admin_logs_selected_global_id_scope_unproven" : "admin_bonus_scope_violation");
        }
        received = true;
        return data;
      });
      // readAdminDisplay can return an offline snapshot. Let React Query
      // retain its last success instead of stamping that fallback as new.
      if (!received) throw new Error("ADMIN_OFFLINE_SNAPSHOT");
      return { result, params: params.toString() };
    },
  });
}

export function useAdminLinkedTransport() {
  const queryClient = useQueryClient();
  const { cacheOwner, sessionRevision, adminViewEpoch } = useAdminReadContext();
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
