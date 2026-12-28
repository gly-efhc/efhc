import { getAuthSessionRevision, readAuthSession, subscribeAuthSessionInvalidation } from "./auth-session";

const EVENT = "efhc:admin-view-changed";
type Session = Readonly<{ revision: number; epoch: number; authorization: string; expiresAt: number }>;
type View = { owner: string; session: Session; readonly: boolean };
let view: View | null = null;
let accessEpoch = 0;
let invalidationSubscribed = false;
export function getAdminViewEpoch(): number { return accessEpoch; }
let expiryTimer: ReturnType<typeof setTimeout> | undefined;

// The token is already held by the authenticated tab. Never persist another
// copy, use a Global ID as a credential, or restore an Admin grant from disk.
export function captureAdminSession(): Session | null {
  const credential = readAuthSession();
  return credential ? {
    revision: getAuthSessionRevision(),
    epoch: accessEpoch,
    authorization: credential.token_type + " " + credential.access_token,
    expiresAt: Date.parse(credential.expires_at),
  } : null;
}
function sameSession(a: Session | null, b: Session | null): boolean {
  return Boolean(a && b && a.revision === b.revision && a.epoch === b.epoch &&
    a.authorization === b.authorization && a.expiresAt === b.expiresAt);
}
export function isAdminSessionCurrent(session: Session | null): boolean {
  return sameSession(session, captureAdminSession());
}
function validView(): View | null {
  return view && view.session.revision === getAuthSessionRevision() &&
    view.session.expiresAt > Date.now() ? view : null;
}
function emit(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(EVENT));
}
function clearView(): void {
  accessEpoch++;
  if (expiryTimer !== undefined) clearTimeout(expiryTimer);
  expiryTimer = undefined;
  if (view) { view = null; emit(); }
}
function scheduleExpiry(): void {
  if (expiryTimer !== undefined) clearTimeout(expiryTimer);
  if (!view || typeof window === "undefined") return;
  const remaining = view.session.expiresAt - Date.now();
  if (remaining <= 0) { clearView(); return; }
  expiryTimer = setTimeout(scheduleExpiry, Math.min(remaining, 2_147_483_647));
}

/** Presentation-only proof; never serialized, never sent as authorization. */
export function getAdminDisplayProof(owner: string | null): object | null {
  const current = validView();
  return owner && current?.owner === owner ? current : null;
}
export function cachedAdminView(owner: string | null): "allowed" | "readonly" | null {
  const current = validView();
  return owner && current?.owner === owner ? current.readonly ? "readonly" : "allowed" : null;
}
/** Called only after a live, matching /admin/access response. */
export function rememberAdminView(owner: string, session: Session | null): boolean {
  if (!/^\d{10}$/.test(owner) || owner === "0000000000" ||
      !session || !isAdminSessionCurrent(session)) return false;
  if (typeof window !== "undefined" && !invalidationSubscribed) {
    subscribeAuthSessionInvalidation(clearView);
    invalidationSubscribed = true;
  }
  const current = validView();
  if (current?.owner === owner && sameSession(current.session, session)) {
    current.readonly = false;
  } else {
    view = {owner, session, readonly: false};
  }
  scheduleExpiry();
  emit();
  return true;
}
export function forgetAdminView(owner: string | null, session?: Session | null): void {
  if (view?.owner === owner && (session === undefined || sameSession(view.session, session))) clearView();
  else if (!view && session && isAdminSessionCurrent(session)) clearView();
}
/** Only transport unavailability, never validation/auth errors, permits fallback. */
export function isAdminUnavailableError(error: unknown): boolean {
  const e = error as { name?: string; status?: number } | null;
  return e?.name === "TypeError" || e?.name === "TimeoutError" ||
    [502, 503, 504].includes(Number(e?.status));
}
export function markAdminUnavailable(owner: string | null): boolean {
  const current = validView();
  if (!owner || current?.owner !== owner || !isAdminSessionCurrent(current.session)) return false;
  if (!current.readonly) { current.readonly = true; emit(); }
  return true;
}
export function subscribeAdminView(listener: () => void): () => void {
  window.addEventListener(EVENT, listener);
  return () => window.removeEventListener(EVENT, listener);
}
/** Revalidate before the original unsent command, never replay a sent request. */
export async function allowAdminCommand(path: string, method: string, refresh: () => Promise<unknown>,
  bindRecoveredContext?: (check: () => boolean) => void): Promise<boolean> {
  const normalized = path.replace(/^\/api(?=\/)/, "").split("?")[0];
  if (method === "GET" || !(normalized === "/admin" || normalized.startsWith("/admin/"))) return true;
  const current = view;
  if (!current?.readonly) return true;
  const original = current.session;
  await revalidateAdminView(current.owner, refresh);
  const stillCurrent = () => validView() === current && !current.readonly && isAdminSessionCurrent(original);
  if (!stillCurrent()) return false;
  bindRecoveredContext?.(stillCurrent);
  return true;
}

/** Recover only the proof that was current when the live access check began. */
export async function revalidateAdminView(owner: string, refresh: () => Promise<unknown>): Promise<void> {
  const current = view;
  if (!current?.readonly || current.owner !== owner) return;
  if (validView() !== current || !isAdminSessionCurrent(current.session)) { clearView(); return; }
  try {
    const result = await refresh() as {global_id?: string; role?: string} | null;
    if (validView() !== current || !isAdminSessionCurrent(current.session)) return;
    if (result?.global_id === current.owner && typeof result.role === "string" && result.role.trim()) {
      rememberAdminView(current.owner, current.session);
    } else forgetAdminView(current.owner, current.session);
  } catch (error) {
    if (!isAdminUnavailableError(error)) forgetAdminView(current.owner, current.session);
  }
}
