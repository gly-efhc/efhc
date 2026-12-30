/**
 * Owner-scoped persistence for independently connected official TonConnect
 * SDK instances. Foundation only: the caller must supply the authoritative,
 * currently verified server scope and binding lookup. Registry state and SDK
 * storage are different things; metadata never proves session availability.
 *
 * No protocol logic, raw SDK keys, credential export, disconnect or migration.
 */
import type { IStorage } from "@tonconnect/sdk";

export const MAX_TONCONNECT_SESSIONS = 5;
export const LEGACY_TONCONNECT_SLOT = "legacy";
const NAMESPACE = "efhc.tonconnect.sessions";
const LEGACY_OWNER_KEY = NAMESPACE + ".legacy-owner";
const LOCK = NAMESPACE + ".registry";
type BrowserStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;
export type VerifiedWalletScope = Readonly<{
  globalId: string;
  // Ephemeral authority revision supplied by the verified auth/signed Shop
  // context, never a bearer credential and never persisted by this helper.
  revision: string;
}>;
export type WalletSessionSlot = Readonly<{
  id: string;
  // null means reserved for a new connection, not an existing session.
  address: string | null;
  selectedOrder: number;
}>;
export type OfficialWalletObservation = Readonly<{
  slotId: string;
  address: string;
  chain: string;
  connected: boolean;
}>;
type Registry = {
  owner: string;
  order: number;
  slots: WalletSessionSlot[];
};
type Dependencies = {
  storage: BrowserStorage;
  currentScope(): VerifiedWalletScope | null;
  isVerifiedBinding(address: string): boolean;
  // All registry mutations, including the shared legacy claim, execute
  // under a single cross-tab lock. No localStorage fake mutex is substituted.
  exclusive<T>(name: string, action: () => T): Promise<T>;
  newId?(): string;
};

function assert(condition: unknown, code: string): asserts condition {
  if (!condition) throw new Error(code);
}

function validGlobalId(value: unknown): value is string {
  return typeof value === "string" && /^\d{10}$/.test(value)
    && value !== "0000000000";
}

function validSlot(value: unknown): value is string {
  return value === LEGACY_TONCONNECT_SLOT || (
    typeof value === "string"
    && /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/.test(value)
  );
}

// Callers canonicalize official SDK and server binding addresses at their
// existing TON address boundary before supplying an observation.
function validAddress(value: unknown): value is string {
  if (typeof value !== "string" || !/^(?:0|-?[1-9]\d*):[a-f0-9]{64}$/.test(value)) return false;
  const workchain = Number(value.split(":")[0]);
  return Number.isInteger(workchain) && workchain >= -2147483648 && workchain <= 2147483647;
}

function nonnegative(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) >= 0;
}

export function browserWalletRegistryLock<T>(
  name: string, action: () => T,
): Promise<T> {
  const locks = globalThis.navigator?.locks;
  if (!locks) return Promise.reject(new Error("TONCONNECT_REGISTRY_LOCK_UNAVAILABLE"));
  return locks.request(name, { mode: "exclusive" }, action);
}

export class WalletSessionRegistry {
  private readonly scope: VerifiedWalletScope;
  private readonly indexKey: string;

  constructor(scope: VerifiedWalletScope, private readonly deps: Dependencies) {
    assert(validGlobalId(scope.globalId) && typeof scope.revision === "string"
      && scope.revision.length > 0, "TONCONNECT_SCOPE_INVALID");
    this.scope = { ...scope };
    this.indexKey = NAMESPACE + ".index." + scope.globalId;
    this.assertCurrent();
  }

  private assertCurrent() {
    const current = this.deps.currentScope();
    assert(current?.globalId === this.scope.globalId
      && current.revision === this.scope.revision, "TONCONNECT_SCOPE_NOT_CURRENT");
  }

  private read(): Registry {
    this.assertCurrent();
    const stored = this.deps.storage.getItem(this.indexKey);
    if (stored === null) return { owner: this.scope.globalId, order: 0, slots: [] };
    const value: unknown = JSON.parse(stored);
    assert(value !== null && typeof value === "object", "TONCONNECT_REGISTRY_INVALID");
    const record = value as Partial<Registry>;
    assert(record.owner === this.scope.globalId && nonnegative(record.order)
      && Array.isArray(record.slots) && record.slots.length <= MAX_TONCONNECT_SESSIONS,
    "TONCONNECT_REGISTRY_INVALID");
    const usedIds = new Set<string>();
    const usedAddresses = new Set<string>();
    const slots: WalletSessionSlot[] = [];
    for (const slot of record.slots) {
      assert(slot && validSlot(slot.id) && !usedIds.has(slot.id)
        && nonnegative(slot.selectedOrder) && slot.selectedOrder <= record.order
        && (slot.address === null ? slot.selectedOrder === 0 : validAddress(slot.address)),
      "TONCONNECT_REGISTRY_INVALID");
      assert(slot.id !== LEGACY_TONCONNECT_SLOT || slot.address !== null,
        "TONCONNECT_REGISTRY_INVALID");
      if (slot.address !== null) {
        assert(!usedAddresses.has(slot.address), "TONCONNECT_REGISTRY_INVALID");
        usedAddresses.add(slot.address);
      }
      usedIds.add(slot.id);
      // Reconstruct only known nonsecret metadata fields.
      slots.push({ id: slot.id, address: slot.address, selectedOrder: slot.selectedOrder });
    }
    return { owner: record.owner, order: record.order, slots };
  }

  private write(registry: Registry) {
    this.assertCurrent();
    this.deps.storage.setItem(this.indexKey, JSON.stringify(registry));
  }

  list(): readonly WalletSessionSlot[] {
    return this.read().slots;
  }

  private mutate<T>(action: () => T): Promise<T> {
    this.assertCurrent();
    return this.deps.exclusive(LOCK, () => {
      this.assertCurrent();
      return action();
    });
  }

  reserveEmptySlot(): Promise<WalletSessionSlot> {
    return this.mutate(() => {
      const registry = this.read();
      assert(registry.slots.length < MAX_TONCONNECT_SESSIONS,
        "TONCONNECT_SESSION_LIMIT");
      const id = (this.deps.newId ?? (() => globalThis.crypto.randomUUID()))();
      assert(validSlot(id) && id !== LEGACY_TONCONNECT_SLOT
        && !registry.slots.some(slot => slot.id === id), "TONCONNECT_SLOT_INVALID");
      const slot = { id, address: null, selectedOrder: 0 };
      registry.slots.push(slot);
      this.write(registry);
      return slot;
    });
  }

  /**
   * This helper never probes SDK internals. The official default SDK may
   * restore its existing legacy session in isolation. Do not expose it to
   * app features before its observed address matches an active verified
   * binding of the current server owner.
   */
  canProbeLegacy(): boolean {
    const registry = this.read();
    const owner = this.deps.storage.getItem(LEGACY_OWNER_KEY);
    return (owner === null || owner === this.scope.globalId)
      && (registry.slots.some(slot => slot.id === LEGACY_TONCONNECT_SLOT)
        || registry.slots.length < MAX_TONCONNECT_SESSIONS);
  }

  private assertObservation(observed: OfficialWalletObservation) {
    this.assertCurrent();
    assert(validSlot(observed.slotId) && validAddress(observed.address)
      && observed.chain === "-239" && observed.connected === true
      && this.deps.isVerifiedBinding(observed.address),
    "TONCONNECT_OBSERVATION_UNVERIFIED");
  }

  /**
   * Record a newly proved connection. Restore callbacks for an existing
   * verified connection are idempotent and never change recency.
   */
  recordVerified(observed: OfficialWalletObservation): Promise<WalletSessionSlot> {
    return this.mutate(() => {
      this.assertObservation(observed);
      const registry = this.read();
      const existing = registry.slots.find(slot => slot.id === observed.slotId);
      assert(!registry.slots.some(slot => slot.id !== observed.slotId
        && slot.address === observed.address), "TONCONNECT_ADDRESS_ALREADY_REGISTERED");
      const legacy = observed.slotId === LEGACY_TONCONNECT_SLOT;
      if (legacy) assert(this.canProbeLegacy(), "TONCONNECT_LEGACY_OWNER_CONFLICT");
      if (existing?.address !== null && existing !== undefined) {
        assert(existing.address === observed.address, "TONCONNECT_SLOT_ADDRESS_CHANGED");
        return existing;
      }
      assert(existing || legacy, "TONCONNECT_SLOT_UNKNOWN");
      if (!existing) assert(registry.slots.length < MAX_TONCONNECT_SESSIONS,
        "TONCONNECT_SESSION_LIMIT");
      assert(Number.isSafeInteger(registry.order + 1), "TONCONNECT_REGISTRY_INVALID");
      const slot = {
        id: observed.slotId,
        address: observed.address,
        selectedOrder: ++registry.order,
      };
      if (existing) registry.slots = registry.slots.map(item => item.id === slot.id ? slot : item);
      else registry.slots.push(slot);
      // Claim only the nonsecret owner marker; never copy/rewrite default
      // SDK storage. A partial write fails safe (legacy remains reserved).
      if (legacy) this.deps.storage.setItem(LEGACY_OWNER_KEY, this.scope.globalId);
      this.write(registry);
      return slot;
    });
  }

  private available(slot: WalletSessionSlot, observed: OfficialWalletObservation): boolean {
    return slot.id === observed.slotId
      && slot.address !== null && slot.address === observed.address
      && observed.connected === true && observed.chain === "-239"
      && this.deps.isVerifiedBinding(slot.address)
      && (slot.id !== LEGACY_TONCONNECT_SLOT
        || this.deps.storage.getItem(LEGACY_OWNER_KEY) === this.scope.globalId);
  }

  // Read-only: last selected/verified AVAILABLE SDK session; never infer the
  // external wallet app's foreground account, and never change stored order.
  lastAvailable(observations: readonly OfficialWalletObservation[]): WalletSessionSlot | null {
    const registry = this.read();
    const available = registry.slots.filter(slot => observations.some(observed =>
      this.available(slot, observed)));
    return available.sort((a, b) => b.selectedOrder - a.selectedOrder
      || a.id.localeCompare(b.id))[0] ?? null;
  }

  // Only call on explicit selection after a verified definite cancellation,
  // refusal, or no outstanding request. Never send a transaction from here.
  select(observed: OfficialWalletObservation): Promise<WalletSessionSlot> {
    return this.mutate(() => {
      this.assertObservation(observed);
      const registry = this.read();
      const slot = registry.slots.find(item => this.available(item, observed));
      assert(slot, "TONCONNECT_SLOT_UNAVAILABLE");
      assert(Number.isSafeInteger(registry.order + 1), "TONCONNECT_REGISTRY_INVALID");
      const updated = { ...slot, selectedOrder: ++registry.order };
      registry.slots = registry.slots.map(item => item.id === slot.id ? updated : item);
      this.write(registry);
      return updated;
    });
  }

  // Explicit user cancellation of a NEW empty connect, or an observed
  // targeted official disconnect followed by explicit detach/revocation.
  // Metadata removal cannot delete any SDK storage or revoke a session.
  forgetMetadata(slotId: string, expectedAddress: string | null,
    observedDisconnected: true): Promise<void> {
    return this.mutate(() => {
      assert(observedDisconnected === true, "TONCONNECT_DISCONNECT_UNCONFIRMED");
      const registry = this.read();
      const slot = registry.slots.find(item => item.id === slotId);
      assert(slot && slot.address === expectedAddress, "TONCONNECT_SLOT_UNAVAILABLE");
      registry.slots = registry.slots.filter(item => item.id !== slotId);
      this.write(registry);
      // Preserve the owner marker even after legacy detach; the SDK alone
      // owns its default storage. Never hand it over to a different owner.
    });
  }

  /**
   * For legacy use the official SDK's original default storage (undefined),
   * only after claim/current scope verification. Additional slots use an
   * opaque key prefix through the SDK's public IStorage interface. No scan,
   * export, copy or application-triggered clear is possible.
   */
  storageFor(slotId: string): IStorage | undefined {
    const requireSlot = () => {
      const slot = this.read().slots.find(item => item.id === slotId);
      assert(slot, "TONCONNECT_SLOT_UNKNOWN");
      if (slot.address !== null) assert(this.deps.isVerifiedBinding(slot.address),
        "TONCONNECT_SLOT_BINDING_NOT_CURRENT");
      if (slot.id === LEGACY_TONCONNECT_SLOT) assert(
        this.deps.storage.getItem(LEGACY_OWNER_KEY) === this.scope.globalId
          && slot.address !== null, "TONCONNECT_LEGACY_OWNER_CONFLICT");
      return slot;
    };
    const slot = requireSlot();
    if (slot.id === LEGACY_TONCONNECT_SLOT) return undefined;
    const prefix = NAMESPACE + ".sdk." + this.scope.globalId + "." + slotId + ":";
    return {
      getItem: async key => {
        requireSlot();
        return this.deps.storage.getItem(prefix + key);
      },
      setItem: async (key, value) => {
        requireSlot();
        this.deps.storage.setItem(prefix + key, value);
      },
      removeItem: async key => {
        requireSlot();
        this.deps.storage.removeItem(prefix + key);
      },
    };
  }
}
