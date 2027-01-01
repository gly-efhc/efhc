import {parseGlobalId} from "../types/identity";
import {getTelegramInitData,getTelegramUser,getTelegramWebApp} from "./telegram";

// Same owner-cache envelope as in userDataCache, using the official native
// device store only in a Telegram launch. This is not a credential store.
const KEY = "efhc.user.read-cache";
type Storage = {
  getItem(key: string, cb: (error: unknown, value: unknown)=>void): unknown;
  setItem(key: string, value: string, cb: (error: unknown, ok: boolean)=>void): unknown;
  removeItem(key: string, cb: (error: unknown, ok: boolean)=>void): unknown;
};
type Scope = {principal: string; origin: string; storage: Storage};
type Binding = {principal: string; origin: string; owner: string};
type Write = {scope: Scope; value: string | null; revision: number; settle?: (ok: boolean)=>void};
let binding: Binding | null = null;
let loaded: Binding | null = null;
let revision = 0;
let pending: Write | null = null;
let removal: Write | null = null;
let writing = false;
let lastSaved: string | null = null;
function scope(): Scope | null {
  const id = getTelegramUser()?.id, init = getTelegramInitData();
  const app = getTelegramWebApp(), storage = app?.DeviceStorage as Storage | undefined;
  const origin = typeof window === "undefined" ? null : window.location?.origin;
  if (!id || !init || !origin || !storage || typeof storage.getItem !== "function" ||
      typeof storage.setItem !== "function" || typeof storage.removeItem !== "function" ||
      (typeof app.isVersionAtLeast === "function" && !app.isVersionAtLeast("9.0"))) return null;
  try {
    const params = new URLSearchParams(init);
    const user = JSON.parse(params.get("user") || "null");
    if (!/^[a-f0-9]{64}$/i.test(params.get("hash") || "") || user?.id !== id) return null;
    return {principal: `telegram:${id}`,origin,storage};
  } catch { return null; }
}
const matches = (a: Pick<Scope,"principal"|"origin">, b: Pick<Scope,"principal"|"origin"> | null) =>
  b !== null && a.principal === b.principal && a.origin === b.origin;
export function confirmTelegramDeviceOwner(owner: string, previous?: string): void {
  const current = scope();
  if (!current) return;
  if (!matches(current,binding) || binding?.owner !== owner) {
    revision++; pending = null; lastSaved = null;
  }
  const prior = matches(current,loaded) ? loaded?.owner : previous;
  if (prior && prior !== owner) {
    loaded = null;
    void enqueueRemoval(current);
  }
  binding = {principal: current.principal,origin: current.origin,owner:parseGlobalId(owner)};
}
export function suspendTelegramDeviceCache(): void {
  revision++; binding = null; pending = null; lastSaved = null;
}
function pump(): void {
  if (writing) return;
  const job = removal ?? pending;
  if (!job) return;
  if (job === removal) removal = null; else pending = null;
  if (!matches(job.scope,scope()) || (job.value !== null && job.revision !== revision)) {
    job.settle?.(false);
    pump(); return;
  }
  writing = true;
  let finished = false;
  const finish = (ok: boolean) => {
    if (finished) return;
    finished = true;
    clearTimeout(timer);
    if (ok && job.revision === revision) {
      lastSaved = job.value;
      if (job.value !== null && binding && matches(job.scope,binding)) loaded = {...binding};
    }
    writing = false;
    job.settle?.(ok);
    pump();
  };
  const timer = setTimeout(()=>finish(false),3000);
  try {
    const done = (error: unknown, ok: boolean) => finish(!error && ok === true);
    if (job.value === null) job.scope.storage.removeItem(KEY,done);
    else job.scope.storage.setItem(KEY,job.value,done);
  } catch { finish(false); }
}
export function writeTelegramDeviceCache(owner: string, raw: string): void {
  const current = scope();
  if (!current || !matches(current,binding) || binding?.owner !== owner) return;
  try {
    const cache = JSON.parse(raw);
    if (cache.owner !== owner || !Array.isArray(cache.entries) || !cache.entries.length) return;
    const value = JSON.stringify({principal:current.principal,origin:current.origin,cache});
    if (value === lastSaved && !writing && !pending) return;
    pending = {scope:current,value,revision};
    pump();
  } catch { /* Optional native persistence never gates display or server reads. */ }
}
function enqueueRemoval(current: Scope): Promise<boolean> {
  return new Promise(resolve=>{
    removal?.settle?.(false);
    // Keep removal ahead of any next verified owner's writes.
    removal = {scope:current,value:null,revision,settle:resolve};
    pump();
  });
}
export function forgetTelegramDeviceCache(): void {
  const current = scope();
  suspendTelegramDeviceCache();
  loaded = null;
  if (current) void enqueueRemoval(current);
}
/** Existing explicit user cache clear only; keep the current live session. */
export async function clearTelegramDeviceCache(owner: string): Promise<void> {
  const current = scope();
  if (!current || (!matches(current,binding) || binding?.owner !== owner) &&
      (!matches(current,loaded) || loaded?.owner !== owner)) return;
  revision++; pending = null; lastSaved = null; loaded = null;
  if (!await enqueueRemoval(current)) throw Error("TELEGRAM_DEVICE_CACHE_CLEAR_FAILED");
}
export async function readTelegramDeviceCache(): Promise<string | null> {
  const current = scope();
  if (!current || removal) return null;
  const started = revision;
  const raw = await new Promise<string | null>(resolve=>{
    let settled = false;
    const finish = (value: string | null) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(value);
    };
    // The native bridge normally responds locally; it cannot block sign-in
    // indefinitely on older/unsupported clients.
    const timer = setTimeout(()=>finish(null),1000);
    try {
      current.storage.getItem(KEY,(error,value)=>finish(!error && typeof value === "string" ? value : null));
    } catch { finish(null); }
  });
  if (!raw || started !== revision || !matches(current,scope())) return null;
  try {
    const value = JSON.parse(raw);
    if (value?.principal !== current.principal || value?.origin !== current.origin ||
        !value.cache || !Array.isArray(value.cache.entries)) return null;
    const owner=parseGlobalId(value.cache.owner);
    loaded={principal:current.principal,origin:current.origin,owner};
    return JSON.stringify(value.cache);
  } catch { return null; }
}
