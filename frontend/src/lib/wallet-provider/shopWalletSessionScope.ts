/**
 * Signed Shop account authority is independent of native browser auth.
 * The page supplies its already-verified owner, binding addresses and
 * current-authority predicate. No bearer or SDK secret enters this layer.
 */
import { TonConnect } from "@tonconnect/sdk";
import type {
  NativeWalletBoot, VerifiedShopWalletScope, WalletBootRequest,
} from "./nativeWalletBootstrapContext";
import type { OfficialWalletObservation, VerifiedWalletScope } from "./walletSessionRegistry";
import {
  authorizeNativeWalletLaunch, canonicalNativeWalletAddress, createNativeWalletRegistry,
  durableWalletLaunch, writeNativeWalletLaunch,
} from "./nativeWalletSessionLaunch";

export function validShopWalletScope(scope: VerifiedShopWalletScope | null | undefined): scope is VerifiedShopWalletScope {
  try {
    return Boolean(scope && /^\d{10}$/.test(scope.owner) && scope.owner !== "0000000000"
      && typeof scope.revision === "string" && scope.revision.length > 0
      && Array.isArray(scope.verifiedAddresses) && scope.stillCurrent());
  } catch { return false; }
}

export function shopVerifiedAddresses(scope: VerifiedShopWalletScope): Set<string> {
  return new Set(scope.verifiedAddresses.flatMap(value => {
    const raw = canonicalNativeWalletAddress(value);
    return raw ? [raw] : [];
  }));
}

/** Returns a restoration candidate; only the real SDK can make it live. */
export function buildShopWalletBoot(options: {
  scope: VerifiedShopWalletScope;
  currentScope(): VerifiedShopWalletScope | null | undefined;
  request: WalletBootRequest;
  manifestUrl: string;
  local: Storage;
  session: Storage;
  currentObservation(): OfficialWalletObservation | null;
}): NativeWalletBoot | null {
  const initial = options.scope;
  if (!validShopWalletScope(initial)) return null;
  const scope: VerifiedWalletScope = { globalId: initial.owner, revision: initial.revision };
  const sameOwner = () => {
    const live = options.currentScope();
    return validShopWalletScope(live) && live.owner === initial.owner;
  };
  // Dynamic binding lookup: every SDK storage access checks current
  // verified Shop authority and active address eligibility.
  const bindings = shopVerifiedAddresses(initial);
  const refreshBindings = () => {
    const live = options.currentScope();
    if (!validShopWalletScope(live) || live.owner !== initial.owner) return false;
    bindings.clear();
    for (const address of shopVerifiedAddresses(live)) bindings.add(address);
    return true;
  };
  const registryOptions = {
    scope, currentScope: () => sameOwner() && refreshBindings() ? scope : null,
    local: options.local, bindings,
  };
  const hint = options.request;
  const requested = hint && hint !== "discover" && hint.owner === initial.owner
    && hint.shopRevision === initial.revision ? hint : null;
  const launch = requested || durableWalletLaunch(registryOptions);
  if (!launch || (launch.address === null && !requested)) return null;
  const storage = authorizeNativeWalletLaunch(launch, registryOptions);
  if (storage === null) return null;
  const connector = storage === undefined ? null : new TonConnect({ manifestUrl: options.manifestUrl, storage });
  return {
    kind: "shop", launch, connector, stillCurrent: sameOwner,
    async recordObserved(observed) {
      const live = options.currentScope();
      if (!validShopWalletScope(live) || live.owner !== launch.owner || observed.slotId !== launch.slotId
        || (launch.address !== null && observed.address !== launch.address) || observed.chain !== "-239" || !observed.connected) return false;
      const sameObservation = () => {
        const actual = options.currentObservation();
        return Boolean(actual?.connected && actual.address === observed.address && actual.chain === "-239");
      };
      const exact = () => {
        const current = options.currentScope();
        return validShopWalletScope(current) && current.owner === live.owner && current.revision === live.revision
          && sameObservation() && shopVerifiedAddresses(current).has(observed.address);
      };
      if (!exact()) return false;
      try {
        const registry = createNativeWalletRegistry({ ...registryOptions, currentScope: () => exact() ? scope : null });
        await registry.recordVerified(observed);
        await registry.select(observed);
        if (!exact()) return false;
        writeNativeWalletLaunch(options.session, { owner: launch.owner, slotId: launch.slotId,
          address: observed.address, mode: "active", shopRevision: live.revision });
        return true;
      } catch { return false; }
    },
  };
}
