import type { TonWalletTransaction } from "../ton/tx";
import dynamic from "next/dynamic";
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  TonConnectUIProvider,
  useTonAddress,
  useTonConnectUI,
  useTonWallet,
} from "@tonconnect/ui-react";

import type { TonConnectUI } from "@tonconnect/ui";
import { NativeWalletBootstrapContext, type NativeWalletBoot } from "./nativeWalletBootstrapContext";
import { readNativeWalletLaunch, type NativeWalletLaunch } from "./nativeWalletSessionLaunch";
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
  const [hydrated, setHydrated] = useState(false);
  const [tonRuntime, setTonRuntime] = useState<TonConnectRuntimeSnapshot | null>(null);
  const [request, setRequest] = useState<NativeWalletLaunch | null | undefined>(undefined);
  const [boot, setBoot] = useState<NativeWalletBoot | null | undefined>(undefined);
  const [dispatches, setDispatches] = useState(0);
  const onScopedDispatch = useCallback((delta: number) => setDispatches(count => Math.max(0, count + delta)), []);
  const resolve = useCallback((value: NativeWalletBoot | null) => {
    setBoot(previous => previous === undefined ? value : previous);
  }, []);
  useEffect(() => {
    let selected: NativeWalletLaunch | null = null;
    try {
      if (props.nativeScopedWalletEnabled) selected = readNativeWalletLaunch(window.sessionStorage);
    } catch { /* preserve default official startup */ }
    setRequest(selected);
    setHydrated(true);
  // The official UI singleton is selected once per document, not on navigation.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (boot?.connector && !props.nativeScopedWalletEnabled && dispatches === 0) {
      // ADMIN/Shop require their existing independent default transport;
      // a document boundary is the official singleton's lifetime boundary.
      window.location.reload();
    }
  }, [boot, props.nativeScopedWalletEnabled, dispatches]);
  const context = useMemo(() => ({ request, ready: boot ?? null, resolve }), [request, boot, resolve]);
  const bootstrapReady = request !== undefined && (request === null || boot !== undefined);

  return (
    <NativeWalletBootstrapContext.Provider value={context}>
    <WalletProviderRuntime runtime={tonRuntime} scopedBoot={boot ?? null} nativeScopeEnabled={Boolean(props.nativeScopedWalletEnabled)} onScopedDispatch={onScopedDispatch}>
      {props.children}
      {hydrated && bootstrapReady ? (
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
    scopedBoot: NativeWalletBoot | null;
    nativeScopeEnabled: boolean;
    onScopedDispatch(delta: number): void;
  }>,
) {
  const tonConnectUI = props.runtime?.tonConnectUI ?? null;
  const tonWallet = props.runtime?.tonWallet ?? null;
  const tonAddress = props.runtime?.tonAddress ?? "";
  const restoreSettled = props.runtime?.restoreSettled ?? false;
  const tonModalOpened = props.runtime?.modalOpened ?? false;
  const assertScopedAuthority = useCallback((financial = false) => {
    const scoped = props.scopedBoot;
    if (!scoped?.connector) return;
    if (!props.nativeScopeEnabled || !scoped.stillCurrent()) {
      throw new WalletAdapterUnavailableError("tonconnect");
    }
    if (financial) {
      const selected = readNativeWalletLaunch(window.sessionStorage);
      if (!selected || selected.mode !== "active"
        || selected.owner !== scoped.launch.owner || selected.slotId !== scoped.launch.slotId
        || selected.address !== tonConnectUI?.connector.account?.address) {
        throw new WalletAdapterUnavailableError("tonconnect");
      }
    }
  }, [props.scopedBoot, props.nativeScopeEnabled, tonConnectUI]);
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
    assertScopedAuthority(true);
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
  }, [tonConnectUI, restoreSettled, assertScopedAuthority]);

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
      const scoped = Boolean(props.scopedBoot?.connector);
      if (scoped) props.onScopedDispatch(1);
      try { return await activeAdapter.sendTransaction(tx); }
      finally { if (scoped) props.onScopedDispatch(-1); }
    },
    [activeAdapter, assertScopedAuthority, props.scopedBoot, props.onScopedDispatch],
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
