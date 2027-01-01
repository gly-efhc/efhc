/** Unsigned one-click direct-deposit draft, never a transaction or credential. */
const KEY = "efhc.direct-deposit-intent.v1:";
const ownerKey = (owner: string) => KEY + owner;
const TTL_MS = 10 * 60_000;
type StoragePort = Pick<Storage, "getItem" | "setItem" | "removeItem">;
export type DirectDepositIntent = Readonly<{
  v: 1; id: string; owner: string; host: string; amount: string;
  expiresAt: number; challenge: string | null; slotId: string | null;
}>;
export type DirectDepositContinuation = Readonly<{
  intent: DirectDepositIntent; address: string; revision: number;
}>;
function validOwner(owner: string): boolean {
  return /^\d{10}$/.test(owner) && owner !== "0000000000";
}
function validAmount(amount: string): boolean {
  return /^(?:0|[1-9]\d*)(?:\.\d{0,7}[1-9])?$/.test(amount) && /[1-9]/.test(amount) && amount.length <= 64;
}
function validNonce(value: unknown): value is string {
  return typeof value === "string" && /^[A-Za-z0-9_-]{16,128}$/.test(value);
}
function validIntent(value: unknown, now: number): value is DirectDepositIntent {
  if (!value || typeof value !== "object") return false;
  const x = value as Partial<DirectDepositIntent>;
  return x.v === 1 && typeof x.id === "string" && /^[a-f0-9-]{36}$/.test(x.id)
    && typeof x.owner === "string" && validOwner(x.owner)
    && typeof x.host === "string" && x.host.length > 0 && x.host.length <= 253
    && typeof x.amount === "string" && validAmount(x.amount)
    && typeof x.expiresAt === "number" && Number.isSafeInteger(x.expiresAt)
    && x.expiresAt > now && x.expiresAt <= now + TTL_MS
    && (x.challenge === null || validNonce(x.challenge))
    && (x.slotId === null || (typeof x.slotId === "string" && /^[a-f0-9-]{36}$/.test(x.slotId)));
}
function read(storage: StoragePort | null, owner: string): unknown {
  if (!validOwner(owner)) return null;
  try { return JSON.parse(storage?.getItem(ownerKey(owner)) || "null"); }
  catch { return null; }
}
export function browserDirectDepositStorage(): StoragePort | null {
  try { return typeof window === "undefined" ? null : window.localStorage; }
  catch { return null; }
}
export function loadDirectDepositIntent(storage: StoragePort | null, owner: string, host: string, now = Date.now()): DirectDepositIntent | null {
  const record = read(storage, owner);
  if (!validIntent(record, now) || record.owner !== owner || record.host !== host) return null;
  return { v: 1, id: record.id, owner: record.owner, host: record.host, amount: record.amount,
    expiresAt: record.expiresAt, challenge: record.challenge, slotId: record.slotId };
}
export function clearDirectDepositIntent(storage: StoragePort | null, intent: DirectDepositIntent | null): boolean {
  if (!storage || !intent) return false;
  try {
    const value = read(storage, intent.owner) as Partial<DirectDepositIntent> | null;
    if (value?.id !== intent.id || value.owner !== intent.owner || value.host !== intent.host) return false;
    storage.removeItem(ownerKey(intent.owner));
    return storage.getItem(ownerKey(intent.owner)) === null;
  } catch { return false; }
}
export function startDirectDepositIntent(storage: StoragePort | null, owner: string, host: string, amount: string, now = Date.now()): DirectDepositIntent | null {
  if (!storage || !validOwner(owner) || !validAmount(amount) || !host || host.length > 253) return null;
  try {
    const secure = globalThis.crypto;
    const id = typeof secure.randomUUID === "function" ? secure.randomUUID() : (() => {
      const b = secure.getRandomValues(new Uint8Array(16));
      b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
      const hex = Array.from(b, n => n.toString(16).padStart(2, "0")).join("");
      return [hex.slice(0,8), hex.slice(8,12), hex.slice(12,16), hex.slice(16,20), hex.slice(20)].join("-");
    })();
    const intent = { v: 1 as const, id, owner, host, amount, expiresAt: now + TTL_MS, challenge: null, slotId: null };
    storage.setItem(ownerKey(owner), JSON.stringify(intent));
    return loadDirectDepositIntent(storage, owner, host, now)?.id === id ? intent : null;
  } catch { return null; }
}
export function setDirectDepositChallenge(storage: StoragePort | null, intent: DirectDepositIntent, challenge: string): DirectDepositIntent | null {
  if (!storage || !validNonce(challenge)) return null;
  const value = loadDirectDepositIntent(storage, intent.owner, intent.host);
  if (!value || value.id !== intent.id || value.amount !== intent.amount
    || (value.challenge !== null && value.challenge !== challenge)) return null;
  const next = { ...value, challenge };
  try {
    storage.setItem(ownerKey(intent.owner), JSON.stringify(next));
    return loadDirectDepositIntent(storage, intent.owner, intent.host)?.challenge === challenge ? next : null;
  } catch { return null; }
}
export function setDirectDepositLaunchSlot(storage: StoragePort | null, intent: DirectDepositIntent, slotId: string): DirectDepositIntent | null {
  if (!storage || !/^[a-f0-9-]{36}$/.test(slotId)) return null;
  const value = loadDirectDepositIntent(storage, intent.owner, intent.host);
  if (!value || value.id !== intent.id || value.challenge !== null || value.slotId !== null) return null;
  const next = { ...value, slotId };
  try {
    storage.setItem(ownerKey(intent.owner), JSON.stringify(next));
    return loadDirectDepositIntent(storage, intent.owner, intent.host)?.slotId === slotId ? next : null;
  } catch { return null; }
}
/** Exact one-shot consumption before dispatch; no persisted continuation grant. */
export function claimDirectDepositIntent(storage: StoragePort | null, intent: DirectDepositIntent, owner: string, host: string, amount: string): boolean {
  const value = loadDirectDepositIntent(storage, owner, host);
  return Boolean(value && value.id === intent.id && value.amount === amount
    && value.challenge !== null && value.challenge === intent.challenge && clearDirectDepositIntent(storage, value));
}
