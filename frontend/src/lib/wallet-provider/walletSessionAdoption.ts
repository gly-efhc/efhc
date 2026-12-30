/**
 * Adopt the unchanged legacy SDK session as account slot zero only after
 * server-verified ownership. Failure is metadata-only and cannot change
 * existing wallet transport or the user's ability to sign in or buy.
 */
import { Address } from "@ton/core/dist/address/Address";
import {
  LEGACY_TONCONNECT_SLOT,
  WalletSessionRegistry,
  browserWalletRegistryLock,
  type OfficialWalletObservation,
  type VerifiedWalletScope,
} from "./walletSessionRegistry";

type Binding = Readonly<{
  wallet_address: string;
  is_active: boolean;
  proof_verified: boolean;
  is_project_test?: boolean;
}>;

type Adoption = {
  scope: VerifiedWalletScope;
  currentScope(): VerifiedWalletScope | null;
  currentObservation(): OfficialWalletObservation | null;
  loadBindings(): Promise<readonly Binding[]>;
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem">;
  exclusive?: typeof browserWalletRegistryLock;
};

function canonicalAddress(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    if (!Address.isRaw(value) && Address.parseFriendly(value).isTestOnly) return null;
    return Address.parse(value).toRawString();
  } catch {
    return null;
  }
}

/** Account data comes exclusively from the same official SDK snapshot. */
export function observedLegacyWallet(raw: unknown): OfficialWalletObservation | null {
  const account = (raw as { account?: { address?: unknown; chain?: unknown } } | null)?.account;
  const address = canonicalAddress(account?.address);
  if (!address || account?.chain !== "-239") return null;
  return { slotId: LEGACY_TONCONNECT_SLOT, address, chain: "-239", connected: true };
}

function sameScope(a: VerifiedWalletScope | null, b: VerifiedWalletScope): boolean {
  return Boolean(a && a.globalId === b.globalId && a.revision === b.revision);
}

function sameObservation(a: OfficialWalletObservation | null, b: OfficialWalletObservation): boolean {
  return Boolean(a && a.slotId === b.slotId && a.address === b.address
    && a.chain === b.chain && a.connected === true);
}

export async function adoptLegacyOfficialSession(input: Adoption): Promise<boolean> {
  const scope = input.scope;
  if (!sameScope(input.currentScope(), scope)) return false;
  const observed = input.currentObservation();
  if (!observed || observed.slotId !== LEGACY_TONCONNECT_SLOT
    || observed.chain !== "-239" || !observed.connected) return false;
  try {
    const bindings = await input.loadBindings();
    // /wallets/me is authenticated under the original server authority.
    // Do not reuse a response after account, credential or SDK session changes.
    if (!sameScope(input.currentScope(), scope)
      || !sameObservation(input.currentObservation(), observed)) return false;
    const verified = new Set<string>();
    for (const binding of bindings) {
      const address = canonicalAddress(binding.wallet_address);
      if (address && binding.is_active && binding.proof_verified && !binding.is_project_test) {
        verified.add(address);
      }
    }
    if (!verified.has(observed.address)) return false;
    const registry = new WalletSessionRegistry(scope, {
      storage: input.storage,
      currentScope: () => sameScope(input.currentScope(), scope)
        && sameObservation(input.currentObservation(), observed) ? scope : null,
      isVerifiedBinding: address => verified.has(address),
      exclusive: input.exclusive || browserWalletRegistryLock,
    });
    if (!registry.canProbeLegacy()) return false;
    await registry.recordVerified(observed);
    return true;
  } catch {
    // No change to the single official SDK instance, sign-in, payment
    // flow or default localStorage when lookup/locks/metadata are unavailable.
    return false;
  }
}
