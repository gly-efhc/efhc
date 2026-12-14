import type { QueryClient } from "@tanstack/react-query";
import { captureAdminSession, forgetAdminView, getAdminDisplayProof, isAdminSessionCurrent,
  isAdminUnavailableError, markAdminUnavailable } from "./adminViewState";

/** Only data fetched in the currently server-confirmed Admin session is
 * eligible for offline display. Legacy owner-only disk records are never read. */
const KEY = "EFHC_ADMIN_READ_CACHE_V1";
export {KEY as legacyAdminReadCacheKey};
export const adminLinkedKeys = {
  all: ["admin-linked"] as const,
  request: (path: string) => ["admin-linked", path] as const,
};
let activeOwner: string | null = null;
let activeProof: object | null = null;
let values: Record<string, unknown> = {};
let generation = 0;
let resetGeneration = 0;
const cacheable = (path: string) => path.startsWith("/admin/") && !/\/(access|auth|roles|permissions|secrets|handoff)(\/|\?|$)/.test(path);

export async function readAdminDisplay<T>(
  owner: string | null,
  path: string,
  fetchConfirmed: () => Promise<T>,
  mode: "display" | "live" = "display",
): Promise<T> {
  if (!owner || !cacheable(path)) return fetchConfirmed();
  const session = captureAdminSession();
  const proof = getAdminDisplayProof(owner);
  if (activeOwner !== owner || activeProof !== proof) {
    generation++;
    activeOwner = owner;
    activeProof = proof;
    values = {};
  }
  const requestedGeneration = generation;
  const requestedResetGeneration = resetGeneration;
  const current = () => requestedGeneration === generation &&
    activeOwner === owner && activeProof === proof &&
    isAdminSessionCurrent(session) && getAdminDisplayProof(owner) === proof;
  try {
    const data = await fetchConfirmed();
    if (requestedResetGeneration !== resetGeneration) throw new Error("ADMIN_DISPLAY_CLEARED");
    if (!current()) throw new Error("ADMIN_READ_CONTEXT_CHANGED");
    if (proof && mode === "display") values[path] = data;
    return data;
  } catch (error) {
    if (!current()) throw error;
    const status = Number((error as {status?: number} | null)?.status);
    if (status === 401 || status === 403) {
      forgetAdminView(owner, session);
      // Rejection must invalidate in-memory data even if disk is unavailable.
      generation++;
      values = {};
      throw error;
    }
    if (proof && isAdminUnavailableError(error) && markAdminUnavailable(owner) && mode === "display" &&
        Object.prototype.hasOwnProperty.call(values, path)) return values[path] as T;
    throw error;
  }
}

/** Same reset contract: invalidate in-flight reads before clearing data. */
export function clearAdminDisplaySnapshots(client?: QueryClient): void {
  generation++;
  resetGeneration++;
  values = {};
  client?.removeQueries({ queryKey: adminLinkedKeys.all });
  if (activeOwner && typeof window !== "undefined") window.localStorage.removeItem(`${KEY}:${activeOwner}`);
}
