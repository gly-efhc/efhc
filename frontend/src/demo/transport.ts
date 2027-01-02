/** Neon TEST remote API: same route + payload + response schemas as production. */
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../lib/auth-session";
import { ApiError, normalizeApiPath, isScopedShopTransport, type ApiRequestOptions, type HttpMethod } from "../lib/api";
import { type ApiTransport } from "../data/transport";
import { demoApiOrigin } from "./config";
import { invalidateDemoCredential, currentDemoSessionScope, sessionCsrf } from "./session";
import { demoFetch } from "./request";

export async function demoRawRequest(
  path: string, method: HttpMethod, options: ApiRequestOptions = {},
): Promise<Response> {
  const requireCurrentOperation = () => {
    if (options.beforeSend && !options.beforeSend()) {
      throw new ApiError({ status: 409, code: "CONFIRMED_OPERATION_CONTEXT_CHANGED" });
    }
  };
  requireCurrentOperation();
  const scopedShop = isScopedShopTransport(path, method, options);
  const scope = currentDemoSessionScope();
  const guest = scope === "guest" || scope === "visual";
  const normalized = normalizeApiPath(path);
  const telegramSessionIssue = method === "POST" && normalized === "/api/auth/telegram/session";
  // Preview writes use canonical TEST APIs, guest scope remains read-only.
  // Both are enforced on the isolated Neon TEST backend.
  const endpoint = guest && method === "POST" && normalized.split("?")[0] === "/api/sync/me"
    ? "/api/sync/me?fresh=0" : normalized;
  const headers: Record<string, string> = { ...(options.headers || {}) };
  if (scopedShop) delete headers.Authorization;
  const bearer = scopedShop ? null : getAuthAuthorizationHeader();
  // Signed Telegram login creates its own session; never depend on a previous TEST lease.
  if (bearer && !headers.Authorization && !telegramSessionIssue) headers.Authorization = bearer;
  if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;
  if (options.requestId) headers["X-Request-ID"] = options.requestId;
  // The isolated Genesis TEST guest can submit wallet ownership evidence only
  // to the two canonical proof-verified routes. All other guest writes retain
  // the existing server-side read-only/financial guards.
  const guestTonProofWrite = currentDemoSessionScope() === "guest"
    && method === "POST"
    && [
      "/api/wallets/tonconnect/check-proof",
      "/api/wallets/connect",
    ].includes(normalized.split("?")[0]);
  const guestActivityWrite = currentDemoSessionScope() === "guest"
    && method === "POST"
    && normalized.split("?")[0] === "/api/deposit/direct-check";
  const guestExportGrantWrite = guest && method === "POST"
    && normalized.split("?")[0] === "/api/profile/history/export-ticket";
  if (!scopedShop && (guestTonProofWrite || guestActivityWrite || guestExportGrantWrite || (
      method !== "GET" && scope === "operator" && !telegramSessionIssue &&
      normalized !== "/api/staging/login" && normalized !== "/api/staging/guest"
  ))) {
    headers["X-EFHC-Test-CSRF"] = await sessionCsrf();
  }
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  requireCurrentOperation();
  const response = await demoFetch(`${demoApiOrigin()}${endpoint}`, {
    method, headers, credentials: scopedShop ? "omit" : "include", cache: "no-store", signal: options.signal,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  if (response.status === 401 && !telegramSessionIssue && !scopedShop) invalidateDemoCredential(headers.Authorization || null);
  return response;
}

export const demoBackendTransport: ApiTransport = {
  async request<T>(path: string, method: HttpMethod, options: ApiRequestOptions): Promise<T> {
    const sessionRevision = getAuthSessionRevision();
    const response = await demoRawRequest(path, method, options);
    if (!response.ok) {
      const payload: unknown = await response.json().catch(() => null);
      const errorCode = payload && typeof payload === "object"
        ? String((payload as Record<string, unknown>).code || (payload as Record<string, unknown>).detail || "DEMO_API_FAILED")
        : "DEMO_API_FAILED";
      throw new ApiError({ status: response.status, code: errorCode, payload });
    }
    // Match the production transport: only a successful response from the
    // same auth revision may prove response scope to the caller.
    if (sessionRevision === getAuthSessionRevision()) options.onResponseHeaders?.(response.headers);
    if (response.status === 204) return undefined as T;
    const type = response.headers.get("content-type") || "";
    if (!type.includes("application/json")) return undefined as T;
    return await response.json() as T;
  },
  requestRaw: demoRawRequest,
};
