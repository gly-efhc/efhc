import type { TonWalletTransaction } from "../ton/tx";
import dynamic from "next/dynamic";
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  TonConnectUIProvider,
  useTonAddress,
  useTonConnectUI,
  useTonWallet,
} from "@tonconnect/ui-react";

import type { TonConnectUI } from "@tonconnect/ui";
import { NativeWalletBootstrapContext, useNativeWalletBootstrap, type NativeWalletBoot, type WalletBootRequest, type VerifiedShopWalletScope, type RetainedWalletSelection, type RetainedWalletSelectionResult } from "./nativeWalletBootstrapContext";
import { readNativeWalletLaunch, createNativeWalletRegistry, canonicalNativeWalletAddress, requestNativeSelectWallet, requestNativeAddWallet, writeNativeWalletLaunch } from "./nativeWalletSessionLaunch";
import { observedLegacyWallet } from "./walletSessionAdoption";
import { validShopWalletScope, shopVerifiedAddresses, buildShopWalletBoot } from "./shopWalletSessionScope";
import { GENESIS_WALLET_CHAIN, requireGenesisWalletNetwork } from "../ton/testnet-guard";
import { OFFICIAL_WALLET_ROOT_ID } from "./officialOverlay";
import type { Lang } from "../i18n";
import { isTonConnectUserRejected, tonConnectLanguage, tonConnectTheme } from "../tonconnect";
import { observeTonConnectLifecycle, publishTonConnectConnectionEnd } from "./tonConnectLifecycle";
import { canSettleTonConnectRestore, isTonConnectRestoreSnapshotReady } from "./tonConnectRestoreGate";
import { requestTonAccountLoginChallenge, type TonAccountLoginChallenge } from "../ton-auth";
import {
  createNativeGramWalletAdapter,
} from "./adapters/NativeGramWalletAdapter";
import {
  createTelegramWalletAdapter,
} from "./adapters/TelegramWalletAdapter";
import { createTonConnectAdapter } from "./adapters/TonConnectAdapter";
import {
  WalletAdapterUnavailableError,
  type PreparedWalletProof,
  type WalletAdapter,
  type WalletAdapterDescriptor,
  type WalletAdapterId,
  type WalletBindingResult,
  type WalletSession,
  type WalletTransactionResult,
  type WalletView,
} from "./types";

const STORAGE_KEY = "efhc.walletProvider.v1";
const DEFAULT_ADAPTER: WalletAdapterId = "tonconnect";
const ADAPTER_ORDER: WalletAdapterId[] = [
  "tonconnect",
  "telegram_wallet",
  "native_gram_wallet",
];

function isWalletAdapterId(value: unknown): value is WalletAdapterId {
  return ADAPTER_ORDER.includes(value as WalletAdapterId);
}

function configuredAdapter(): WalletAdapterId | null {
  const value = process.env.NEXT_PUBLIC_EFHC_WALLET_PROVIDER?.trim();
  return isWalletAdapterId(value) ? value : null;
}

function storedAdapter(): WalletAdapterId | null {
  if (typeof window === "undefined") return null;
  try {
    const value = window.localStorage.getItem(STORAGE_KEY);
    return isWalletAdapterId(value) ? value : null;
  } catch {
    return null;
  }
}

function storeAdapter(id: WalletAdapterId) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(STORAGE_KEY, id);
  } catch {
    // Selection persistence is UI convenience only.
  }
}

async function signTonData(tonConnectUI: TonConnectUI, payload: Parameters<TonConnectUI["signData"]>[0], embedded = false) {
  return embedded ? tonConnectUI.signData(payload, { enableEmbeddedRequest: true }) : tonConnectUI.signData(payload);
}
async function signTonMessage(tonConnectUI: TonConnectUI, payload: Parameters<TonConnectUI["signMessage"]>[0], embedded = false) {
  return embedded ? tonConnectUI.signMessage(payload, { enableEmbeddedRequest: true }) : tonConnectUI.signMessage(payload);
}

type WalletProviderValue = {
  activeAdapterId: WalletAdapterId;
  activeAdapterLabel: string;
  adapters: WalletAdapterDescriptor[];
  session: WalletSession | null;
  address: string;
  providerName: string;
  restoreSettled: boolean;
  modalOpened: boolean;
  selectAdapter(id: WalletAdapterId): void;
  listWallets(adapterId?: WalletAdapterId): Promise<WalletView[]>;
  prepareProof(): Promise<PreparedWalletProof | null>;
  beginTonAccountLogin(stillCurrent: () => boolean): Promise<TonAccountLoginChallenge>;
  beginAdminPayoutConnection(stillCurrent: () => boolean): Promise<void>;
  beginShopPaymentConnection(stillCurrent: () => boolean, proofPayload: string | null, wallet?: WalletView): Promise<void>;
  connect(wallet?: WalletView): Promise<void>;
  bindWallet(
    proofState: PreparedWalletProof | null,
  ): Promise<WalletBindingResult | null>;
  disconnect(): Promise<void>;
  sendTransaction(
    tx: TonWalletTransaction,
  ): Promise<WalletTransactionResult>;
  isUserRejected(error: unknown): boolean;
  requestTonDataSignature(payload: Parameters<TonConnectUI["signData"]>[0], embedded?: boolean): ReturnType<typeof signTonData>;
  requestTonMessageSignature(payload: Parameters<TonConnectUI["signMessage"]>[0], embedded?: boolean): ReturnType<typeof signTonMessage>;
};

type WalletProviderProps = React.PropsWithChildren<{
  manifestUrl: string;
  nativeScopedWalletEnabled?: boolean;
  /** Opt in only with signed Shop scope bridge wired in the page. */
  shopScopedWalletEnabled?: boolean;
  returnUrl?: string;
  restoreConnection?: boolean;
  language: Lang;
  themeMode: "auto" | "dark" | "light";
  telegramScheme: "light" | "dark";
}>;

const WalletProviderContext =
  createContext<WalletProviderValue | null>(null);

// Pages Router must not mount the official provider during SSR. Keep the
// pre-hydration EFHC shell visible (including protected static pages) and
// switch to the single real TON provider after the browser hydrates.
const OfficialTonConnectProvider = dynamic(
  () => import("@tonconnect/ui-react").then((mod) => mod.TonConnectUIProvider),
  { ssr: false },
);
const DISCONNECTED_WALLET_CONTEXT: WalletProviderValue = {
  activeAdapterId: "tonconnect",
  activeAdapterLabel: "TON Connect",
  adapters: [
    { id: "tonconnect", label: "TON Connect", available: false, connected: false },
  ],
  session: null,
  address: "",
  providerName: "tonconnect",
  restoreSettled: false,
  modalOpened: false,
  selectAdapter: () => { throw new WalletAdapterUnavailableError("tonconnect"); },
  listWallets: async () => [],
  prepareProof: async () => null,
  beginTonAccountLogin: async () => { throw new WalletAdapterUnavailableError("tonconnect"); },
  beginAdminPayoutConnection: async () => { throw new WalletAdapterUnavailableError("tonconnect"); },
  beginShopPaymentConnection: async () => { throw new WalletAdapterUnavailableError("tonconnect"); },
  connect: async () => { throw new WalletAdapterUnavailableError("tonconnect"); },
  bindWallet: async () => null,
  disconnect: async () => undefined,
  sendTransaction: async () => { throw new WalletAdapterUnavailableError("tonconnect"); },
  isUserRejected: () => false,
  requestTonDataSignature: async () => { throw new WalletAdapterUnavailableError("tonconnect"); },
  requestTonMessageSignature: async () => { throw new WalletAdapterUnavailableError("tonconnect"); },
};

/**
 * Single application-facing wallet root. TonConnect is mounted as one
 * adapter; no page or feature imports its SDK directly.
 */
type TonConnectRuntimeSnapshot = {
  tonConnectUI: TonConnectUI;
  tonWallet: ReturnType<typeof useTonWallet>;
  tonAddress: string;
  restoreSettled: boolean;
  modalOpened: boolean;
};

/**
 * Stable EFHC application shell. The official provider is a sibling of
 * application pages, not their parent: loading its browser-only SDK must
 * never unmount protected pages after their first render.
 */
export function WalletProvider(props: WalletProviderProps) {
  const [clientHydrated, setClientHydrated] = useState(false);
  const [tonRuntime, setTonRuntime] = useState<TonConnectRuntimeSnapshot | null>(null);
  const [request, setRequest] = useState<WalletBootRequest>(undefined);
  const [boot, setBoot] = useState<NativeWalletBoot | null | undefined>(undefined);
  const [dispatches, setDispatches] = useState(0);
  const onScopedDispatch = useCallback((delta: number) => setDispatches(count => Math.max(0, count + delta)), []);
  const resolve = useCallback((value: NativeWalletBoot | null) => {
    setBoot(previous => previous === undefined ? value : previous);
  }, []);
  useEffect(() => {
    let selected: WalletBootRequest = null;
    try {
      if (props.nativeScopedWalletEnabled || props.shopScopedWalletEnabled) selected = readNativeWalletLaunch(window.sessionStorage) || "discover";
    } catch { /* preserve default official startup */ }
    setRequest(selected);
    setClientHydrated(true);
  // The official UI singleton is selected once per document, not on navigation.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (boot?.connector && dispatches === 0
      && !(boot.kind === "native" ? props.nativeScopedWalletEnabled : props.shopScopedWalletEnabled)) {
      // Official UI singleton has one document lifetime. Never replace a
      // scoped USER/Shop connector with the separate ADMIN operator connector.
      window.location.reload();
    }
  }, [boot, props.nativeScopedWalletEnabled, props.shopScopedWalletEnabled, dispatches]);
  const shopScope = useRef<VerifiedShopWalletScope | null | undefined>(undefined);
  const [shopScopeRevision, updateShopScope] = useState(0);
  const publicState = useRef({ boot, tonRuntime, dispatches, shopEnabled: Boolean(props.shopScopedWalletEnabled) });
  publicState.current = { boot, tonRuntime, dispatches, shopEnabled: Boolean(props.shopScopedWalletEnabled) };
  const authorizeShopWalletScope = useCallback(async (scope: VerifiedShopWalletScope | null) => {
    const previous = shopScope.current;
    const valid = validShopWalletScope(scope) ? scope : null;
    shopScope.current = valid;
    const key = (value: VerifiedShopWalletScope | null | undefined) =>
      value === undefined ? "pending" : value === null ? "none"
        : JSON.stringify([value.owner, value.revision, [...shopVerifiedAddresses(value)].sort()]);
    if (key(previous) !== key(valid)) updateShopScope(v => v + 1);
  }, []);
  const currentShopObservation = useCallback(() => {
    const runtime = publicState.current.tonRuntime;
    const observed = runtime?.restoreSettled ? observedLegacyWallet(runtime.tonWallet) : null;
    const active = publicState.current.boot?.launch;
    return observed && active ? { ...observed, slotId: active.slotId } : observed;
  }, []);
  useEffect(() => {
    if (!props.shopScopedWalletEnabled || request === undefined || boot !== undefined
      || shopScope.current === undefined) return;
    try {
      const scope = shopScope.current;
      const candidate = validShopWalletScope(scope) ? buildShopWalletBoot({
        scope, currentScope: () => shopScope.current, request,
        manifestUrl: props.manifestUrl, local: window.localStorage,
        session: window.sessionStorage, currentObservation: currentShopObservation,
      }) : null;
      resolve(candidate);
    } catch { resolve(null); }
  }, [props.shopScopedWalletEnabled, props.manifestUrl, request, boot, shopScopeRevision, currentShopObservation, resolve]);

  const recordShopObservation = useCallback(async () => {
    const state = publicState.current;
    const scope = shopScope.current;
    const observed = currentShopObservation();
    if (!state.shopEnabled || !validShopWalletScope(scope) || !observed
      || !shopVerifiedAddresses(scope).has(observed.address)) return false;
    if (state.boot?.kind === "shop") return state.boot.recordObserved(observed);
    // Existing default transport: retain it as the legacy slot only after
    // the signed Shop profile has proved that this exact address belongs.
    const proofScope = { globalId: scope.owner, revision: scope.revision };
    const currentScope = () => {
      const live = shopScope.current;
      const now = currentShopObservation();
      return validShopWalletScope(live) && live.owner === scope.owner
        && live.revision === scope.revision && now?.address === observed.address
        && shopVerifiedAddresses(live).has(observed.address) ? proofScope : null;
    };
    try {
      const registry = createNativeWalletRegistry({
        scope: proofScope, currentScope, local: window.localStorage,
        bindings: shopVerifiedAddresses(scope),
      });
      await registry.recordVerified(observed);
      return true;
    } catch { return false; }
  }, [currentShopObservation]);
  const observedAddress = tonRuntime?.restoreSettled ? tonRuntime.tonWallet?.account.address : undefined;
  useEffect(() => { if (observedAddress) void recordShopObservation(); },
    [observedAddress, boot, shopScopeRevision, recordShopObservation]);
  const selectRetainedWalletSession = useCallback(async (
    selection: RetainedWalletSelection,
  ): Promise<RetainedWalletSelectionResult> => {
    const live = shopScope.current;
    const state = publicState.current;
    const address = canonicalNativeWalletAddress(selection.address);
    if (!state.shopEnabled || state.dispatches > 0 || !address
      || !validShopWalletScope(live) || live.owner !== selection.owner
      || !selection.stillCurrent() || !shopVerifiedAddresses(live).has(address)) return "unavailable";
    const actual = currentShopObservation();
    if (actual?.address === address && actual.chain === "-239" && actual.connected) {
      // Scoped financial transport additionally requires the verified
      // selected marker, installed by recordObserved after real restore.
      if (state.boot?.connector && !await recordShopObservation()) return "unavailable";
      return selection.stillCurrent() && currentShopObservation()?.address === address
        ? "active" : "unavailable";
    }
    const scope = { globalId: live.owner, revision: live.revision };
    const currentScope = () => {
      const now = shopScope.current;
      return validShopWalletScope(now) && now.owner === scope.globalId
        && now.revision === scope.revision && selection.stillCurrent()
        && shopVerifiedAddresses(now).has(address) ? scope : null;
    };
    try {
      return await requestNativeSelectWallet({
        scope, currentScope, bindings: shopVerifiedAddresses(live),
        local: window.localStorage, session: window.sessionStorage, address, shopRevision: live.revision,
      }) && currentScope() ? "switch_reload_required" : "unavailable";
    } catch { return "unavailable"; }
  }, [currentShopObservation, recordShopObservation]);
  const requestShopWalletAddition = useCallback(async (
    selection: Omit<RetainedWalletSelection, "address">,
  ): Promise<"reload_required" | "unavailable"> => {
    const live = shopScope.current;
    const state = publicState.current;
    const actual = currentShopObservation();
    if (!state.shopEnabled || state.dispatches > 0 || !actual
      || !state.tonRuntime?.restoreSettled || !validShopWalletScope(live)
      || live.owner !== selection.owner || !selection.stillCurrent()
      || !shopVerifiedAddresses(live).has(actual.address)) return "unavailable";
    const scope = { globalId: live.owner, revision: live.revision };
    const currentScope = () => {
      const now = shopScope.current;
      const latest = currentShopObservation();
      return validShopWalletScope(now) && now.owner === scope.globalId
        && now.revision === scope.revision && selection.stillCurrent()
        && latest?.address === actual.address && latest.slotId === actual.slotId
        && shopVerifiedAddresses(now).has(actual.address) ? scope : null;
    };
    try {
      return await requestNativeAddWallet({
        scope, currentScope, bindings: shopVerifiedAddresses(live),
        currentWallet: actual, shopRevision: live.revision,
        local: window.localStorage, session: window.sessionStorage,
      }) && currentScope() ? "reload_required" : "unavailable";
    } catch { return "unavailable"; }
  }, [currentShopObservation]);
  const consumeShopWalletAddition = useCallback((
    selection: Omit<RetainedWalletSelection, "address">,
  ): boolean => {
    const live = shopScope.current;
    const state = publicState.current;
    const selected = state.boot;
    if (!state.shopEnabled || state.dispatches > 0 || !validShopWalletScope(live)
      || live.owner !== selection.owner || !selection.stillCurrent()
      || selected?.kind !== "shop" || !selected.connector || !selected.stillCurrent()
      || !state.tonRuntime?.restoreSettled || selected.connector.connected
      || state.tonRuntime.tonWallet) return false;
    try {
      const marker = readNativeWalletLaunch(window.sessionStorage);
      if (!marker || marker.mode !== "add" || marker.address !== null
        || marker.owner !== live.owner || marker.shopRevision !== live.revision
        || marker.slotId !== selected.launch.slotId) return false;
      writeNativeWalletLaunch(window.sessionStorage, { ...marker, mode: "pending" });
      return true;
    } catch { return false; }
  }, []);
  const context = useMemo(() => ({
    request, ready: boot ?? null, resolve,
    nativeEnabled: Boolean(props.nativeScopedWalletEnabled),
    shopEnabled: Boolean(props.shopScopedWalletEnabled),
    shopRevision: shopScope.current?.revision ?? null,
    onScopedDispatch, authorizeShopWalletScope, selectRetainedWalletSession,
    requestShopWalletAddition, consumeShopWalletAddition,
  }), [request, boot, resolve, props.nativeScopedWalletEnabled, props.shopScopedWalletEnabled,
    onScopedDispatch, authorizeShopWalletScope, selectRetainedWalletSession, requestShopWalletAddition, consumeShopWalletAddition, shopScopeRevision]);
  // The application subtree is always mounted. Only the official browser
  // UI sibling waits for hydration and a resolved, verified owner selection.
  const hydrated = clientHydrated && request !== undefined && (request === null || boot !== undefined);

  return (
    <NativeWalletBootstrapContext.Provider value={context}>
    <WalletProviderRuntime runtime={tonRuntime}>
      {props.children}
      {hydrated ? (
        <OfficialTonConnectProvider
          {...(boot?.connector ? { connector: boot.connector } : { manifestUrl: props.manifestUrl })}
          widgetRootId={OFFICIAL_WALLET_ROOT_ID}
          enableAndroidBackHandler={false}
          restoreConnection={props.restoreConnection}
          actionsConfiguration={{
            returnStrategy: "back",
            ...(props.returnUrl ? { twaReturnUrl: props.returnUrl as `${string}://${string}` } : {}),
            // Keep official pre-sign, success and error action dialogs visible
            // rather than dropping the only payment feedback after handoff.
            modals: "all",
          }}
          uiPreferences={{
            theme: tonConnectTheme(props.themeMode, props.telegramScheme) as any,
          }}
          walletsPreferredFeatures={{
            sendTransaction: { minMessages: 1 },
          }}
        >
          <TonConnectRuntimeBridge
            language={props.language}
            themeMode={props.themeMode}
            telegramScheme={props.telegramScheme}
            returnUrl={props.returnUrl}
            onUpdate={setTonRuntime}
          />
        </OfficialTonConnectProvider>
      ) : null}
    </WalletProviderRuntime>
    </NativeWalletBootstrapContext.Provider>
  );
}

/** Only this bridge is nested under the browser-only official provider. */
function TonConnectRuntimeBridge(props: {
  language: Lang;
  themeMode: "auto" | "dark" | "light";
  telegramScheme: "light" | "dark";
  returnUrl?: string;
  onUpdate: (value: TonConnectRuntimeSnapshot) => void;
}) {
  const [tonConnectUI, setTonConnectOptions] = useTonConnectUI();
  const tonWallet = useTonWallet();
  const tonAddress = useTonAddress();
  const [restoreCompleted, setRestoreSettled] = useState(false);
  const restoreSettled = isTonConnectRestoreSnapshotReady(
    restoreCompleted, tonConnectUI.connected,
    tonConnectUI.account?.address, tonWallet?.account?.address,
  );
  const [modalOpened, setModalOpened] = useState(false);
  const [singleModalOpened, setSingleModalOpened] = useState(false);

  // The SDK can resolve its initial wait while its HTTP bridge is still
  // restoring. Only the SDK owns its connection and storage. Do not create
  // another connection, disconnect or copy transport secrets to recover it.
  useEffect(() => {
    let active = true;
    let initialFinished = false;
    let finished = false;
    let probing = false;
    let timer: number | null = null;
    setRestoreSettled(false);
    const markReady = () => {
      if (!active || finished) return;
      finished = true;
      if (timer !== null) window.clearTimeout(timer);
      timer = null;
      setRestoreSettled(true);
      console.info("EFHC_TONCONNECT_RESTORE", tonConnectUI.connected ? "restored" : "disconnected");
    };
    const probe = async () => {
      if (!active || finished || !initialFinished || probing ||
          document.visibilityState === "hidden") return;
      probing = true;
      try {
        const settled = await canSettleTonConnectRestore({
          isConnected: () => tonConnectUI.connected,
          getSessionId: () => tonConnectUI.connector.getSessionId(),
        });
        if (!active || finished) return;
        if (settled) {
          markReady();
        } else if (timer === null) {
          // Recheck only while an unresolved SDK session remains visible,
          // at a bounded cadence; the SDK itself performs bridge recovery.
          timer = window.setTimeout(() => { timer = null; void probe(); }, 60_000);
        }
      } finally {
        probing = false;
      }
    };
    const finishInitialWait = (restored: boolean) => {
      if (!active) return;
      initialFinished = true;
      if (restored || tonConnectUI.connected) markReady();
      else void probe();
    };
    const unsubscribe = tonConnectUI.onStatusChange((wallet) => {
      if (!initialFinished) return;
      if (wallet) markReady();
      else void probe();
    });
    const recheckVisible = () => { void probe(); };
    document.addEventListener("visibilitychange", recheckVisible);
    window.addEventListener("online", recheckVisible);
    void tonConnectUI.connectionRestored.then(finishInitialWait, () => finishInitialWait(false));
    return () => {
      active = false;
      unsubscribe();
      if (timer !== null) window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", recheckVisible);
      window.removeEventListener("online", recheckVisible);
    };
  }, [tonConnectUI]);

  useEffect(() => {
    try {
      setTonConnectOptions({
        language: tonConnectLanguage(props.language) as any,
        actionsConfiguration: {
          returnStrategy: "back",
          twaReturnUrl: props.returnUrl as `${string}://${string}` | undefined,
          modals: "all",
        },
        uiPreferences: {
          theme: tonConnectTheme(props.themeMode, props.telegramScheme) as any,
        },
      });
    } catch {
      // TonConnect UI sync is best effort; adapter remains guarded.
    }
  }, [
    props.language,
    props.telegramScheme,
    props.themeMode,
    props.returnUrl,
    setTonConnectOptions,
  ]);

  useEffect(() => observeTonConnectLifecycle(window), []);

  useEffect(() => {
    if (typeof tonConnectUI?.onStatusChange !== "function") return;
    return tonConnectUI.onStatusChange(() => {
      // The official React hooks already propagate the connected account.
    }, error => {
      tonConnectUI.setConnectRequestParameters(null);
      publishTonConnectConnectionEnd(isTonConnectUserRejected(error) ? "cancelled" : "failed");
    });
  }, [tonConnectUI]);

  useEffect(() => {
    const api = tonConnectUI;
    if (typeof api?.onModalStateChange !== "function") return;
    const unsubscribe = api.onModalStateChange((state) => {
      setModalOpened(state?.status === "opened");
      if (state?.status === "closed" && state.closeReason === "action-cancelled") {
        api.setConnectRequestParameters(null);
        publishTonConnectConnectionEnd("cancelled", api.connected ? api.wallet?.account.address ?? "" : "");
      }
    });
    return () => {
      try {
        unsubscribe?.();
      } catch {
        // no-op
      }
    };
  }, [tonConnectUI]);

  useEffect(() => {
    const api = tonConnectUI;
    if (typeof api?.onSingleWalletModalStateChange !== "function") return;
    const unsubscribe = api.onSingleWalletModalStateChange((state) => {
      setSingleModalOpened(state?.status === "opened");
      if (state?.status === "closed" && state.closeReason === "action-cancelled") {
        api.setConnectRequestParameters(null);
        publishTonConnectConnectionEnd("cancelled", api.connected ? api.wallet?.account.address ?? "" : "");
      }
    });
    return () => { try { unsubscribe?.(); } catch { /* SDK cleanup */ } };
  }, [tonConnectUI]);

  useEffect(() => {
    props.onUpdate({
      tonConnectUI,
      tonWallet,
      tonAddress,
      restoreSettled,
      modalOpened: modalOpened || singleModalOpened,
    });
  }, [
    modalOpened,
    singleModalOpened,
    props.onUpdate,
    restoreSettled,
    tonAddress,
    tonConnectUI,
    tonWallet,
  ]);

  return null;
}

function WalletProviderRuntime(
  props: React.PropsWithChildren<{
    runtime: TonConnectRuntimeSnapshot | null;
  }>,
) {
  const scopedContext = useNativeWalletBootstrap();
  const scopedBoot = scopedContext.ready;
  const scopedEnabled = scopedBoot?.kind === "shop" ? scopedContext.shopEnabled : scopedContext.nativeEnabled;
  const tonConnectUI = props.runtime?.tonConnectUI ?? null;
  const tonWallet = props.runtime?.tonWallet ?? null;
  const tonAddress = props.runtime?.tonAddress ?? "";
  const restoreSettled = props.runtime?.restoreSettled ?? false;
  const tonModalOpened = props.runtime?.modalOpened ?? false;
  const assertScopedAuthority = useCallback((financial = false) => {
    const scoped = scopedBoot;
    if (!scoped?.connector) return;
    if (!scopedEnabled || !scoped.stillCurrent()) {
      throw new WalletAdapterUnavailableError("tonconnect");
    }
    if (financial) {
      const selected = readNativeWalletLaunch(window.sessionStorage);
      if (!selected || selected.mode !== "active"
        || selected.owner !== scoped.launch.owner || selected.slotId !== scoped.launch.slotId
        || selected.address !== tonConnectUI?.connector.account?.address
        || (scoped.kind === "shop" && selected.shopRevision !== scopedContext.shopRevision)) {
        throw new WalletAdapterUnavailableError("tonconnect");
      }
    }
  }, [scopedBoot, scopedEnabled, scopedContext.shopRevision, tonConnectUI]);
  const [adapterRevision, setAdapterRevision] = useState(0);
  const [activeAdapterId, setActiveAdapterId] =
    useState<WalletAdapterId>(
      DEFAULT_ADAPTER,
    );

  const adapters = useMemo<WalletAdapter[]>(() => [
    createTonConnectAdapter({
      tonConnectUI,
      wallet: tonWallet,
      address: tonAddress,
      restoreSettled,
      modalOpened: tonModalOpened,
    }),
    createTelegramWalletAdapter(),
    createNativeGramWalletAdapter(),
  ], [
    restoreSettled,
    tonAddress,
    tonConnectUI,
    tonModalOpened,
    tonWallet,
  ]);

  const adapterMap = useMemo(
    () => new Map(adapters.map((adapter) => [adapter.id, adapter])),
    [adapters],
  );

  useEffect(() => {
    const unsubscribers = adapters.map((adapter) =>
      adapter.subscribe(() => {
      setAdapterRevision((value) => value + 1);
    }));
    return () => {
      for (const unsubscribe of unsubscribers) {
        try {
          unsubscribe();
        } catch {
          // no-op
        }
      }
    };
  }, [adapters]);

  useEffect(() => {
    const preferred = [
      configuredAdapter(),
      storedAdapter(),
      activeAdapterId,
      ...ADAPTER_ORDER,
    ].filter(isWalletAdapterId);
    const selected = preferred.find((id) => (
      adapterMap.get(id)?.getSnapshot().available
    ));
    if (selected && selected !== activeAdapterId) {
      setActiveAdapterId(selected);
    }
  }, [activeAdapterId, adapterMap, adapterRevision]);

  const activeAdapter = adapterMap.get(activeAdapterId)
    || adapterMap.get(DEFAULT_ADAPTER);
  if (!activeAdapter) {
    throw new WalletAdapterUnavailableError(DEFAULT_ADAPTER);
  }
  const activeSnapshot = activeAdapter.getSnapshot();

  const selectAdapter = useCallback((id: WalletAdapterId) => {
    const target = adapterMap.get(id);
    if (!target?.getSnapshot().available) {
      throw new WalletAdapterUnavailableError(id);
    }
    setActiveAdapterId(id);
    storeAdapter(id);
  }, [adapterMap]);

  const listWallets = useCallback(
    (adapterId?: WalletAdapterId) => {
      const target = adapterId ? adapterMap.get(adapterId) : activeAdapter;
      if (!target?.getSnapshot().available) {
        throw new WalletAdapterUnavailableError(adapterId || activeAdapter.id);
      }
      return target.listWallets();
    },
    [activeAdapter, adapterMap],
  );
  const prepareProof = useCallback(
    () => { assertScopedAuthority(); return activeAdapter.prepareProof(); },
    [activeAdapter, assertScopedAuthority],
  );
  const beginTonAccountLogin = useCallback(async (stillCurrent: () => boolean) => {
    assertScopedAuthority();
    if (!tonConnectUI || !restoreSettled || !stillCurrent()) {
      throw new WalletAdapterUnavailableError("tonconnect");
    }
    // Account login uses its own server challenge, not a binding challenge.
    // Obtain proof parameters before explicitly replacing an existing SDK connection.
    const approvedWallet = tonConnectUI.connector.wallet;
    const approvedConnected = tonConnectUI.connected;
    const challenge = await requestTonAccountLoginChallenge();
    if (!stillCurrent() || tonConnectUI.connector.wallet !== approvedWallet ||
        tonConnectUI.connected !== approvedConnected) throw new Error("AUTH_SESSION_REPLACED");
    if (approvedConnected) await tonConnectUI.disconnect();
    if (!stillCurrent() || tonConnectUI.connected) throw new Error("AUTH_SESSION_REPLACED");
    setActiveAdapterId("tonconnect");
    storeAdapter("tonconnect");
    tonConnectUI.setConnectionNetwork(GENESIS_WALLET_CHAIN);
    tonConnectUI.setConnectRequestParameters({ state: "ready", value: { tonProof: challenge.payload } });
    try {
      await tonConnectUI.openModal();
    } catch (error) {
      tonConnectUI.setConnectRequestParameters(null);
      throw error;
    }
    return challenge;
  }, [tonConnectUI, restoreSettled, assertScopedAuthority]);

  const beginAdminPayoutConnection = useCallback(async (stillCurrent: () => boolean) => {
    assertScopedAuthority(true);
    if (!tonConnectUI || !restoreSettled || !stillCurrent()) {
      throw new WalletAdapterUnavailableError("tonconnect");
    }
    // A payout transport is not an account login or binding.
    setActiveAdapterId("tonconnect");
    if (tonConnectUI.connected && tonConnectUI.wallet) {
      requireGenesisWalletNetwork(tonConnectUI.wallet.account.chain);
      return;
    }
    if (typeof tonConnectUI.setConnectionNetwork !== "function") {
      throw new Error("TON_WALLET_NETWORK_GUARD_UNAVAILABLE");
    }
    tonConnectUI.setConnectRequestParameters(null);
    tonConnectUI.setConnectionNetwork(GENESIS_WALLET_CHAIN);
    if (!stillCurrent()) throw new Error("AUTH_SESSION_REPLACED");
    await tonConnectUI.openModal();
  }, [tonConnectUI, restoreSettled, assertScopedAuthority]);

  const beginShopPaymentConnection = useCallback(async (stillCurrent: () => boolean, proofPayload: string | null, wallet?: WalletView) => {
    assertScopedAuthority();
    if (scopedBoot?.connector) {
      const marker = readNativeWalletLaunch(window.sessionStorage);
      if (scopedBoot.kind !== "shop" || !proofPayload || !marker || marker.mode !== "pending"
        || marker.address !== null || marker.owner !== scopedBoot.launch.owner
        || marker.slotId !== scopedBoot.launch.slotId || marker.shopRevision !== scopedBoot.launch.shopRevision
        || marker.shopRevision !== scopedContext.shopRevision) {
        throw new WalletAdapterUnavailableError("tonconnect");
      }
    }
    if (!tonConnectUI || !restoreSettled || !stillCurrent() || tonConnectUI.connected) {
      throw new WalletAdapterUnavailableError("tonconnect");
    }
    setActiveAdapterId("tonconnect");
    if (typeof tonConnectUI.setConnectionNetwork !== "function") throw new Error("TON_WALLET_NETWORK_GUARD_UNAVAILABLE");
    tonConnectUI.setConnectionNetwork(GENESIS_WALLET_CHAIN);
    tonConnectUI.setConnectRequestParameters(proofPayload ? { state: "ready", value: { tonProof: proofPayload } } : null);
    if (!stillCurrent()) { tonConnectUI.setConnectRequestParameters(null); throw new Error("AUTH_SESSION_REPLACED"); }
    try {
      if (wallet?.walletKey && typeof tonConnectUI.openSingleWalletModal === "function") await tonConnectUI.openSingleWalletModal(wallet.walletKey);
      else await tonConnectUI.openModal();
    } catch (error) {
      tonConnectUI.setConnectRequestParameters(null);
      throw error;
    }
  }, [tonConnectUI, restoreSettled, assertScopedAuthority, scopedBoot, scopedContext.shopRevision]);

  const connect = useCallback(
    async (wallet?: WalletView) => {
      assertScopedAuthority();
      const target = wallet?.adapterId
        ? adapterMap.get(wallet.adapterId)
        : activeAdapter;
      if (!target?.getSnapshot().available || !target.getSnapshot().restoreSettled) {
        throw new WalletAdapterUnavailableError(
          wallet?.adapterId || activeAdapter.id,
        );
      }
      if (wallet?.adapterId && wallet.adapterId !== activeAdapterId) {
        setActiveAdapterId(wallet.adapterId);
        storeAdapter(wallet.adapterId);
      }
      await target.connect(wallet);
    },
    [activeAdapter, activeAdapterId, adapterMap, assertScopedAuthority],
  );
  const bindWallet = useCallback(
    (proofState: PreparedWalletProof | null) => {
      assertScopedAuthority();
      return activeAdapter.bindWallet(proofState);
    },
    [activeAdapter, assertScopedAuthority],
  );
  const disconnect = useCallback(
    () => { assertScopedAuthority(); return activeAdapter.disconnect(); },
    [activeAdapter, assertScopedAuthority],
  );
  const sendTransaction = useCallback(
    async (tx: TonWalletTransaction) => {
      assertScopedAuthority(true);
      const scoped = Boolean(scopedBoot?.connector);
      if (scoped) scopedContext.onScopedDispatch(1);
      try { return await activeAdapter.sendTransaction(tx); }
      finally { if (scoped) scopedContext.onScopedDispatch(-1); }
    },
    [activeAdapter, assertScopedAuthority, scopedBoot, scopedContext.onScopedDispatch],
  );
  // Optional official signing methods remain opt-in. No existing payment
  // or login calls these methods automatically; no relay is introduced.
  const requestTonDataSignature = useCallback(async (payload: Parameters<TonConnectUI["signData"]>[0], embedded = false) => {
    assertScopedAuthority(true);
    if (!tonConnectUI) throw new WalletAdapterUnavailableError("tonconnect");
    return signTonData(tonConnectUI, payload, embedded);
  }, [tonConnectUI, assertScopedAuthority]);
  const requestTonMessageSignature = useCallback(async (payload: Parameters<TonConnectUI["signMessage"]>[0], embedded = false) => {
    assertScopedAuthority(true);
    if (!tonConnectUI) throw new WalletAdapterUnavailableError("tonconnect");
    return signTonMessage(tonConnectUI, payload, embedded);
  }, [tonConnectUI, assertScopedAuthority]);
  const isUserRejected = useCallback(
    (error: unknown) => activeAdapter.isUserRejected(error),
    [activeAdapter],
  );

  const descriptors = adapters.map((adapter) => {
    const snapshot = adapter.getSnapshot();
    return {
      id: adapter.id,
      label: adapter.label,
      available: snapshot.available,
      connected: Boolean(snapshot.session),
    };
  });

  const value = useMemo<WalletProviderValue>(() => ({
    activeAdapterId: activeAdapter.id,
    activeAdapterLabel: activeAdapter.label,
    adapters: descriptors,
    session: activeSnapshot.session,
    address: activeSnapshot.session?.address || "",
    providerName:
      activeSnapshot.session?.providerName || activeAdapter.id,
    restoreSettled: activeSnapshot.restoreSettled,
    modalOpened: activeSnapshot.modalOpened,
    selectAdapter,
    listWallets,
    prepareProof,
    beginTonAccountLogin,
    beginAdminPayoutConnection,
    beginShopPaymentConnection,
    connect,
    bindWallet,
    disconnect,
    sendTransaction,
    isUserRejected,
    requestTonDataSignature,
    requestTonMessageSignature,
  }), [
    activeAdapter.id,
    activeAdapter.label,
    activeSnapshot.modalOpened,
    activeSnapshot.restoreSettled,
    activeSnapshot.session,
    bindWallet,
    beginTonAccountLogin,
    beginAdminPayoutConnection,
    beginShopPaymentConnection,
    connect,
    descriptors,
    disconnect,
    isUserRejected,
    listWallets,
    prepareProof,
    selectAdapter,
    sendTransaction,
    requestTonDataSignature,
    requestTonMessageSignature,
  ]);

  return (
    <WalletProviderContext.Provider value={props.runtime ? value : DISCONNECTED_WALLET_CONTEXT}>
      {props.children}
    </WalletProviderContext.Provider>
  );
}

export function useWalletProvider(): WalletProviderValue {
  const value = useContext(WalletProviderContext);
  if (!value) {
    throw new Error(
      "useWalletProvider must be used inside WalletProvider",
    );
  }
  return value;
}
