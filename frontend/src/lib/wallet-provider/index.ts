export { WalletProvider, useWalletProvider } from "./WalletProvider";
export { createTonConnectAdapter } from "./adapters/TonConnectAdapter";
export {
  createTelegramWalletAdapter,
  installTelegramWalletBridge,
} from "./adapters/TelegramWalletAdapter";
export {
  createNativeGramWalletAdapter,
  installNativeGramWalletBridge,
} from "./adapters/NativeGramWalletAdapter";
export type {
  EfhcWalletAdapterBridgeV1,
} from "./adapters/bridgeAdapter";
export * from "./types";

export { subscribeTonConnectConnectionEnd, tonConnectLifecycleSnapshot } from "./tonConnectLifecycle";

export { useWalletSessionScope } from "./nativeWalletBootstrapContext";
export type { VerifiedShopWalletScope, RetainedWalletSelection, RetainedWalletSelectionResult } from "./nativeWalletBootstrapContext";
