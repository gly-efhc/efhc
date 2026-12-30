import { createContext, useContext } from "react";
import type { TonConnect } from "@tonconnect/sdk";
import type { NativeWalletLaunch } from "./nativeWalletSessionLaunch";

export type NativeWalletBoot = Readonly<{
  launch: NativeWalletLaunch;
  connector: TonConnect | null;
  stillCurrent(): boolean;
  recordObserved(observation: import("./walletSessionRegistry").OfficialWalletObservation): Promise<boolean>;
}>;
type NativeWalletBootstrap = {
  // undefined: not initialized; null: ordinary legacy path.
  request: NativeWalletLaunch | null | undefined;
  ready: NativeWalletBoot | null;
  resolve(value: NativeWalletBoot | null): void;
};
export const NativeWalletBootstrapContext = createContext<NativeWalletBootstrap>({
  request: null,
  ready: null,
  resolve: () => undefined,
});
export function useNativeWalletBootstrap() {
  return useContext(NativeWalletBootstrapContext);
}
