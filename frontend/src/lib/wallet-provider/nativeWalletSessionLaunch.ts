/**
 * Nonsecret per-tab instruction for an explicit native Wallet document reload.
 * The instruction is only a hint: bootstrap rechecks authenticated owner,
 * registry slot and today's verified server bindings before using SDK storage.
 */
import { Address } from "@ton/core/dist/address/Address";
import {
  LEGACY_TONCONNECT_SLOT,
  WalletSessionRegistry,
  browserWalletRegistryLock,
  type OfficialWalletObservation,
  type VerifiedWalletScope,
} from "./walletSessionRegistry";

const KEY = "efhc.tonconnect.native-slot";
export type NativeWalletLaunch = Readonly<{
  owner: string;
  slotId: string;
  address: string | null;
  mode: "add" | "pending" | "active";
  // Exact nonsecret signed Shop authority digest for an explicit reload hint.
  shopRevision?: string;
}>;
type StoragePort = Pick<Storage, "getItem" | "setItem" | "removeItem">;
export type NativeWalletBinding = Readonly<{
  wallet_address: string; is_active: boolean; proof_verified: boolean;
  is_project_test?: boolean;
}>;

export function canonicalNativeWalletAddress(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    if (!Address.isRaw(value) && Address.parseFriendly(value).isTestOnly) return null;
    return Address.parse(value).toRawString();
  } catch { return null; }
}

function sameScope(a: VerifiedWalletScope | null, b: VerifiedWalletScope): boolean {
  return a?.globalId === b.globalId && a.revision === b.revision;
}

function validLaunch(value: unknown): value is NativeWalletLaunch {
  if (value === null || typeof value !== "object") return false;
  const x = value as Partial<NativeWalletLaunch>;
  return typeof x.owner === "string" && /^\d{10}$/.test(x.owner) && x.owner !== "0000000000"
    && typeof x.slotId === "string" && (x.slotId === LEGACY_TONCONNECT_SLOT
      || /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/.test(x.slotId))
    && (x.shopRevision === undefined || (typeof x.shopRevision === "string" && /^[a-f0-9]{64}$/.test(x.shopRevision)))
    && (x.mode === "active" ? typeof x.address === "string"
      && canonicalNativeWalletAddress(x.address) === x.address
      : (x.mode === "add" || x.mode === "pending")
        && x.address === null && x.slotId !== LEGACY_TONCONNECT_SLOT);
}

export function readNativeWalletLaunch(storage: StoragePort): NativeWalletLaunch | null {
  try {
    const value: unknown = JSON.parse(storage.getItem(KEY) || "null");
    return validLaunch(value) ? value : null;
  } catch { return null; }
}
export function writeNativeWalletLaunch(storage: StoragePort, launch: NativeWalletLaunch) {
  if (!validLaunch(launch)) throw new Error("TONCONNECT_NATIVE_LAUNCH_INVALID");
  storage.setItem(KEY, JSON.stringify(launch));
}

export function verifiedNativeWalletAddresses(bindings: readonly NativeWalletBinding[]): Set<string> {
  const result = new Set<string>();
  for (const binding of bindings) {
    const address = canonicalNativeWalletAddress(binding.wallet_address);
    if (address && binding.is_active && binding.proof_verified && !binding.is_project_test) result.add(address);
  }
  return result;
}

type RegistryOptions = {
  scope: VerifiedWalletScope;
  currentScope(): VerifiedWalletScope | null;
  local: StoragePort;
  bindings: ReadonlySet<string>;
  exclusive?: typeof browserWalletRegistryLock;
};

export function createNativeWalletRegistry(options: RegistryOptions) {
  return new WalletSessionRegistry(options.scope, {
    storage: options.local,
    currentScope: options.currentScope,
    isVerifiedBinding: address => options.bindings.has(address),
    exclusive: options.exclusive || browserWalletRegistryLock,
  });
}

/** Bootstrap may use an opaque SDK store only for an exact, reverified slot. */
export function authorizeNativeWalletLaunch(
  launch: NativeWalletLaunch, options: RegistryOptions,
): ReturnType<WalletSessionRegistry["storageFor"]> | null {
  if (!validLaunch(launch) || launch.owner !== options.scope.globalId
    || !sameScope(options.currentScope(), options.scope)) return null;
  try {
    const registry = createNativeWalletRegistry(options);
    const slot = registry.list().find(s => s.id === launch.slotId && s.address === launch.address);
    if (!slot || (slot.address !== null && !options.bindings.has(slot.address))) return null;
    return registry.storageFor(slot.id);
  } catch { return null; }
}

/**
 * Explicit Wallet action only. Preserve current working session, reserve a
 * fresh SDK slot, and persist a nonsecret launch hint. The caller performs
 * same-route document reload only after the instruction is committed.
 */
export async function requestNativeAddWallet(options: RegistryOptions & {
  session: StoragePort;
  currentWallet: OfficialWalletObservation;
  shopRevision?: string;
}): Promise<boolean> {
  if (!sameScope(options.currentScope(), options.scope)
    || !options.currentWallet.connected || options.currentWallet.chain !== "-239"
    || !options.bindings.has(options.currentWallet.address)) return false;
  try {
    const registry = createNativeWalletRegistry(options);
    await registry.recordVerified(options.currentWallet);
    const next = await registry.reserveEmptySlot();
    if (!sameScope(options.currentScope(), options.scope)) return false;
    writeNativeWalletLaunch(options.session, {
      owner: options.scope.globalId, slotId: next.id, address: null, mode: "add",
      ...(options.shopRevision ? { shopRevision: options.shopRevision } : {}),
    });
    return true;
  } catch { return false; }
}

export async function requestNativeSelectWallet(options: RegistryOptions & {
  session: StoragePort;
  address: string;
  shopRevision?: string;
}): Promise<boolean> {
  if (!sameScope(options.currentScope(), options.scope) || !options.bindings.has(options.address)) return false;
  try {
    const registry = createNativeWalletRegistry(options);
    const slot = registry.list().find(s => s.address === options.address);
    if (!slot || !sameScope(options.currentScope(), options.scope)) return false;
    // Do not mark as selected or claim the session is connected before
    // official restoration on the next document.
    writeNativeWalletLaunch(options.session, {
      owner: options.scope.globalId, slotId: slot.id, address: options.address, mode: "active",
      ...(options.shopRevision ? { shopRevision: options.shopRevision } : {}),
    });
    return true;
  } catch { return false; }
}

/**
 * A durable recency record is only a restoration candidate, never evidence
 * that the wallet is connected now. Read only the freshly verified owner's
 * registry and only addresses still present in its verified binding list.
 */
export function durableWalletLaunch(options: RegistryOptions): NativeWalletLaunch | null {
  try {
    if (!sameScope(options.currentScope(), options.scope)) return null;
    const registry = createNativeWalletRegistry(options);
    const candidates = registry.list()
      .filter(slot => slot.address !== null && options.bindings.has(slot.address))
      .slice().sort((a, b) => b.selectedOrder - a.selectedOrder || a.id.localeCompare(b.id));
    for (const slot of candidates) {
      if (slot.address === null) continue;
      const candidate = { owner: options.scope.globalId, slotId: slot.id, address: slot.address, mode: "active" as const };
      if (authorizeNativeWalletLaunch(candidate, options) !== null) return candidate;
    }
    return null;
  } catch { return null; }
}

/** Explicit direct-deposit binding can preserve an unverified live legacy
 * transport without claiming it as a verified slot or deleting SDK storage. */
export async function requestNativeUnverifiedAddWallet(options: RegistryOptions & {
  session: StoragePort;
}): Promise<boolean> {
  if (!sameScope(options.currentScope(), options.scope)) return false;
  try {
    const registry = createNativeWalletRegistry(options);
    const next = await registry.reserveEmptySlot();
    if (!sameScope(options.currentScope(), options.scope)) return false;
    writeNativeWalletLaunch(options.session, {
      owner: options.scope.globalId, slotId: next.id, address: null, mode: "add",
    });
    return true;
  } catch { return false; }
}
