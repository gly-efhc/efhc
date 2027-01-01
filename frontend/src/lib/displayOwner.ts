import {parseGlobalId, type GlobalId} from "../types/identity";
import {getTelegramInitData,getTelegramUser} from "./telegram";
import {windowStateStorage} from "./windowState";
import {confirmTelegramDeviceOwner,forgetTelegramDeviceCache,suspendTelegramDeviceCache} from "./telegramDeviceCache";
const KEY = "efhc:resolved-display-owner";
const EVENT = "efhc:display-owner-changed";
// A durable hint selects local read-only data, never a credential or permission.
const TELEGRAM_KEY = "efhc:telegram-display-owner";
type Record = {global_id?: string; principal?: string; pending?: boolean};
function principal(): string { const id=getTelegramUser()?.id;return id ? `telegram:${id}` : "browser"; }
function read(): Record {try{return JSON.parse(windowStateStorage().getItem(KEY)||"{}");}catch{return {};}}
function write(value: Record) {windowStateStorage().setItem(KEY,JSON.stringify(value));if(typeof window!=="undefined")window.dispatchEvent?.(new Event(EVENT));}
function telegramDisplayKey(): string | null {
  // The SDK identity is only a local selector. Server verification remains
  // mandatory for creating an association and every authenticated operation.
  const id = getTelegramUser()?.id;
  const init = getTelegramInitData();
  if (!id || !init) return null;
  try {
    const params = new URLSearchParams(init);
    const user = JSON.parse(params.get("user") || "null");
    if (!/^[a-f0-9]{64}$/i.test(params.get("hash") || "") || user?.id !== id) return null;
    return `${TELEGRAM_KEY}:${id}`;
  } catch { return null; }
}
function durableTelegramOwner(): Record {
  const key = telegramDisplayKey();
  if (!key) return {};
  try { return JSON.parse(window.localStorage.getItem(key) || "{}"); }
  catch { return {}; }
}
/** A display association, never an authentication session or an Admin permission. */
export function resolvedDisplayOwner(): GlobalId | null {
  const session=read();
  // The presence of an explicit window association/pending transition takes
  // precedence over disk, including on mismatch and deliberate sign-out.
  const value=session.principal || session.pending ? session : durableTelegramOwner();
  if(value.pending||value.principal!==principal()||!value.global_id)return null;
  try{return parseGlobalId(value.global_id);}catch{return null;}
}
export function recordResolvedDisplayOwner(globalId: string, provider?: string) {
  const value={global_id:parseGlobalId(globalId),principal:principal()};
  if (provider === "telegram") confirmTelegramDeviceOwner(value.global_id,durableTelegramOwner().global_id);
  write(value);
  if (provider !== "telegram") return;
  const key = telegramDisplayKey();
  if (key) try { window.localStorage.setItem(key,JSON.stringify(value)); } catch { /* optional storage */ }
}
export function beginDisplayOwnerResolution(force=false) {
  if (force) suspendTelegramDeviceCache();
  if(force||!resolvedDisplayOwner())write({...read(),pending:true});
}
/** Only called after validating the native owner-scoped cache envelope. */
export function restoreTelegramDisplayOwner(globalId: string): boolean {
  const value=read(), known=resolvedDisplayOwner();
  if (!telegramDisplayKey() || value.pending || (known && known !== globalId)) return false;
  recordResolvedDisplayOwner(globalId);
  return true;
}
export function forgetResolvedDisplayOwner(): void {
  const key = telegramDisplayKey();
  if (key) try { window.localStorage.removeItem(key); } catch { /* optional storage */ }
  beginDisplayOwnerResolution(true);
  forgetTelegramDeviceCache();
}
export function needsTelegramOwnerResolution(): boolean {return Boolean(getTelegramUser()?.id)&&!resolvedDisplayOwner();}
export function subscribeDisplayOwner(listener:()=>void):()=>void {
  if(typeof window==="undefined")return()=>{};
  window.addEventListener(EVENT,listener);return()=>window.removeEventListener(EVENT,listener);
}
