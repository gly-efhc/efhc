import { createContext, useContext } from "react";
import type { TonConnect } from "@tonconnect/sdk";
import type { NativeWalletLaunch } from "./nativeWalletSessionLaunch";

export type VerifiedShopWalletScope = Readonly<{
  owner: string;
  /** Nonsecret, current signed-Shop authority revision; not a bearer. */
  revision: string;
  verifiedAddresses: readonly string[];
  stillCurrent(): boolean;
}>;
export type RetainedWalletSelection = Readonly<{
  owner: string;
  address: string;
  stillCurrent(): boolean;
}>;
export type RetainedWalletSelectionResult = "active" | "switch_reload_required" | "unavailable";
export type WalletBootRequest = NativeWalletLaunch | "discover" | null | undefined;
export type NativeWalletBoot = Readonly<{
  kind: "native" | "shop";
  launch: NativeWalletLaunch;
  connector: TonConnect | null;
  stillCurrent(): boolean;
  recordObserved(observation: import("./walletSessionRegistry").OfficialWalletObservation): Promise<boolean>;
}>;
type NativeWalletBootstrap = {
  request: WalletBootRequest;
  ready: NativeWalletBoot | null;
  nativeEnabled: boolean;
  shopEnabled: boolean;
  resolve(value: NativeWalletBoot | null): void;
  onScopedDispatch(delta: number): void;
  authorizeShopWalletScope(scope: VerifiedShopWalletScope | null): Promise<void>;
  selectRetainedWalletSession(selection: RetainedWalletSelection): Promise<RetainedWalletSelectionResult>;
};
export const NativeWalletBootstrapContext = createContext<NativeWalletBootstrap>({
  request: null,
  ready: null,
  nativeEnabled: false,
  shopEnabled: false,
  resolve: () => undefined,
  onScopedDispatch: () => undefined,
  authorizeShopWalletScope: async () => undefined,
  selectRetainedWalletSession: async () => "unavailable",
});
export function useNativeWalletBootstrap() {
  return useContext(NativeWalletBootstrapContext);
}
/** Public scope API is available before official UI hydration. */
export function useWalletSessionScope() {
  const { authorizeShopWalletScope, selectRetainedWalletSession } = useNativeWalletBootstrap();
  return { authorizeShopWalletScope, selectRetainedWalletSession };
}
