import { JOURNAL_EXPORT_FEEDBACK, type JournalExportFeedback } from "../lib/preparedFileDownload";
import { publicRecipientAddress } from "../lib/ton/publicRecipientAddress";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { getColorThemeDefinition } from "../lib/colorThemeRegistry";
import { useRouter } from "next/router";
import { useQueryClient } from "@tanstack/react-query";
import { useAuthOwnerGlobalId, useAuthSessionController } from "../auth/AuthSessionProvider";
import type { PortugueseLocale } from "../hooks/usePortugueseLocale";
import type { Dict, Lang } from "../lib/i18n";
import { tFromDicts } from "../lib/i18n";
import type { UserSettings } from "../lib/settings";
import { DepositModal } from "./DepositModal";
import { ConfirmationDialog } from "./ui/ConfirmationDialog";
import { Modal } from "./ui/Modal";
import { buildTonAccountLoginProof, type TonAccountLoginChallenge } from "../lib/ton-auth";
import { getAuthSessionRevision } from "../lib/auth-session";
import { getTelegramInitData } from "../lib/telegram";
import { getAuthAuthorizationHeader, subscribeAuthSessionInvalidation } from "../lib/auth-session";
import {
  reconcileTelegramNativeButtons,
  hapticError,
  hapticSelection,
  hapticSuccess,
  hapticTap,
} from "../lib/telegram";
import {
  useWalletProvider,
  subscribeTonConnectConnectionEnd,
  type PreparedWalletProof,
  type WalletConnectionPhase,
  type WalletView,
} from "../lib/wallet-provider";
import { InterfaceIndicators } from "./interface-settings/InterfaceIndicators";
import { GlobalHeader } from "./GlobalHeader";
import { AppNavIcon } from "./icons/AppNavIcon";
import { getUserLevel } from "../lib/skins";
import { profileWalletOptions, useProfileWallets } from "../queries/useProfile";
import { queryKeys } from "../queries/queryKeys";
import {
  FrontendShellFrame,
  FrontendShellMain,
  FrontendShellRoot,
} from "./shell/FrontendShell";
import { NetworkStatus } from "./NetworkStatus";
import { GlobalThemeControl } from
  "./interface-settings/GlobalThemeControl";
import { InterfaceCustomizationButton } from
  "./interface-settings/InterfaceCustomizationButton";
import { useInterfaceCustomization } from
  "../hooks/useInterfaceCustomization";
import { useInterfaceVariantSurface } from
  "../hooks/useInterfaceVariantSurface";
import type { InterfaceAppMode, InterfaceVariantGroup } from
  "../types/interfaceCustomization";
import { useAvatarPreference } from "../queries/useAvatarPreference";
import { getThemePageDescriptor } from "../lib/themePageRegistry";
import { sameTonAddress } from "../lib/wallet-provider/primaryWalletRouting";
import {
  bindingChallengeId,
  recoverSignedBindingProof,
  browserTonProofStorage,
  clearPendingTonProof,
  loadPendingTonProof,
  savePendingTonProof,
} from "../lib/ton/ton-proof-handoff";
import {
  browserDirectDepositStorage, loadDirectDepositIntent, startDirectDepositIntent,
  clearDirectDepositIntent, setDirectDepositChallenge, setDirectDepositLaunchSlot, claimDirectDepositIntent,
  type DirectDepositIntent, type DirectDepositContinuation,
} from "../lib/ton/direct-deposit-intent";
import { isDemoBackendMode, isDemoGuestSession } from "../demo/session";
import { getProfileWallets, type WalletsMeOut } from "../services/profile.service";
import { useNativeWalletBootstrap } from "../lib/wallet-provider/nativeWalletBootstrapContext";
import { observedLegacyWallet } from "../lib/wallet-provider/walletSessionAdoption";
import { createNativeWalletRegistry, canonicalNativeWalletAddress, verifiedNativeWalletAddresses, requestNativeAddWallet, requestNativeUnverifiedAddWallet, requestNativeSelectWallet, readNativeWalletLaunch, writeNativeWalletLaunch } from "../lib/wallet-provider/nativeWalletSessionLaunch";

export type LayoutContextValue = {
  lang: Lang;
  t: (k: string) => string;
  td: (k: string) => string;
  isVip: boolean;
  isAdmin: boolean;
  /** Presentation only; TEST API authorization remains server controlled. */
  canRenderAdminPage?: boolean;
  adminHeaderNavigation?: boolean;
  appMode: InterfaceAppMode;
  settings: UserSettings;
  setLang: (l: Lang, edition?: PortugueseLocale) => void;
  setSettings: (s: UserSettings) => void;
  confirm: (
    kind:
      | "purchase"
      | "withdraw"
      | "convert"
      | "watch_ad"
      | "generic"
      | "journal-export",
    title: string,
    detail?: string,
    actionLabel?: string,
    purpose?: "withdraw-create",
  ) => Promise<boolean>;
  toast: (msg: string, kind?: "success" | "error" | "info", frame?: "theme-border") => void;
  openProfile: (section?: "wallet" | "history") => void;
  openDeposit: () => void;
  openWalletConnect: (mode?: "binding" | "execution_fallback") => void;
  selectNativeWalletSession: (address: string) => void;
  retainedWalletAddresses: readonly string[];
  openAdminPayoutWallet: () => Promise<void>;
  openWalletLogin: () => void;
  disconnectWalletSession: () => void;
  walletConnectionPhase: WalletConnectionPhase;
  walletHint: string | null;
  walletSessionConnected: boolean;
  walletSessionAddress: string | null;
  walletSessionRestoring: boolean;
  walletProofAccepted: boolean;
  availableWallets: WalletView[];
  telegramAvatarUrl: string | null;
  avatarUrl: string | null;
  avatarEnergyVariant: string | null;
};

export const LayoutContext = React.createContext<LayoutContextValue>({
  lang: "en",
  t: (k) => k,
  td: (k) => k,
  isVip: false,
  isAdmin: false,
  appMode: "user",
  settings: {
    lang: "en",
    theme_mode: "auto",
    avatar_source: "telegram",
    avatar_url: null,
    avatar_social_provider: null,
    avatar_social_url: null,
    sfx_enabled: true,
    music_enabled: true,
    sfx_volume: 0.6,
    sfx_pack: "default",
    haptics_enabled: true,
    reduce_motion: false,
    hide_balances: false,
    show_decimal_detail: false,
    interface_settings_version: 4,
    color_theme_id: "CT-01",
    global_theme_id: "01",
    theme_overrides: {},
    interface_variants: {
      SC: "SC-02", HB: "HB-01", HS: "HS-03", EG: "EG-01", BN: "BN-01", EI: "EI-07", PB: "PB-01", RP: "PB-01",
      PH: "PH-01", PT: "PT-01", PC: "PC-01", PA: "PA-01",
      XH: "XH-01", XS: "XS-01", XC: "XC-01", XA: "XA-01",
      TG: "TG-01", RG: "RG-01", KG: "KG-01", WG: "WG-01",
      HU: "HU-01", FQ: "FQ-01", PM: "PM-01", HI: "HI-01",
      WD: "WD-01", AD: "AD-01", BS: "BS-01", ER: "ER-01", AM: "AM-01",
      RM: "RM-01", RA: "RA-01", RI: "RI-01", SU: "SU-01", RT: "RT-01",
    },
    confirm_actions: true,
    confirm_purchase: true,
    confirm_withdraw: true,
    confirm_convert: true,
    confirm_watch_ad: true,
    toasts_enabled: true,
    important_alerts_only: false,
  },
  setLang: () => undefined,
  setSettings: () => undefined,
  confirm: async (kind) => kind !== "journal-export",
  toast: () => undefined,
  openProfile: () => undefined,
  openDeposit: () => undefined,
  openWalletConnect: () => undefined,
  selectNativeWalletSession: () => undefined,
  retainedWalletAddresses: [],
  openAdminPayoutWallet: async () => { throw new Error("ADMIN_PAYOUT_WALLET_UNAVAILABLE"); },
  openWalletLogin: () => undefined,
  disconnectWalletSession: () => undefined,
  walletConnectionPhase: "disconnected",
  walletHint: null,
  walletSessionConnected: false,
  walletSessionAddress: null,
  walletSessionRestoring: false,
  walletProofAccepted: false,
  availableWallets: [],
  telegramAvatarUrl: null,
  avatarUrl: null,
  avatarEnergyVariant: null,
});

function NavItem(props: {
  href: string;
  active: boolean;
  visualLabel: string;
  navKey: string;
  slot: number;
  icon: React.ReactNode;
  onNav: () => void;
}) {
  const router = useRouter();
  // The fixed app dock is always visible; preserve Next's existing route prefetch.
  useEffect(() => {
    void router.prefetch(props.href).catch(() => undefined);
  }, [router, props.href]);
  const stateCls = "text-[var(--tg-text)]";
  return (
    <button
      type="button"
      data-nav-destination={props.href}
      aria-current={props.active ? "page" : undefined}
      aria-label={props.visualLabel}
      data-active={props.active ? "true" : "false"}
      data-nav-key={props.navKey}
      data-nav-slot={props.slot}
      title={props.visualLabel}
      // A native WebView link menu cannot target a button with no href.
      onContextMenu={(event) => event.preventDefault()}
      style={{ userSelect: "none", WebkitUserSelect: "none", WebkitTouchCallout: "none" } as React.CSSProperties}
      onClick={() => {
        props.onNav();
        if (props.active && window.location.pathname === props.href) return;
        void router.push(props.href).catch(() => undefined);
      }}
      className={
        "flex flex-col items-center justify-center transition " +
        "text-xs font-semibold efhc-game-nav-button " +
        "efhc-game-nav_item " +
        stateCls
      }
    >
      <span className="efhc-game-nav_icon">{props.icon}</span>
      <span className="efhc-game-nav_label">{props.visualLabel}</span>
    </button>
  );
}

export function Layout(
  props: React.PropsWithChildren<{
    lang: Lang;
    uiDict: Dict;
    ruDict: Dict;
    descDict: Dict;
    telegramProviderId: number | null;
    telegramName: string;
    telegramAvatarUrl?: string | null;
    snapshot?: {
      profile: {
        username?: string | null;
        is_vip?: boolean;
        has_activ?: boolean;
        main_balance: string;
        bonus_balance: string;
        total_generated_kwh: string;
      };
    } | null;
    isVip: boolean;
    isAdmin: boolean;
    settings: UserSettings;
    setLang: (l: Lang, edition?: PortugueseLocale) => void;
    setSettings: (s: UserSettings) => void;
    shopSkinBgUrl?: string | null;
  }>,
) {
  const router = useRouter();
  const customization = useInterfaceCustomization();
  const navSurface = useInterfaceVariantSurface<HTMLDivElement>("BN");
  const t = useMemo(
    () => (k: string) => tFromDicts(k, props.uiDict, props.ruDict),
    [props.uiDict, props.ruDict],
  );
  const td = useMemo(
    () => (k: string) =>
      props.descDict[k] || tFromDicts(k, props.uiDict, props.ruDict),
    [props.descDict, props.uiDict, props.ruDict],
  );
  const [depositOpen, setDepositOpen] = useState(false);
  const [directIntent, setDirectIntent] = useState<DirectDepositIntent | null>(null);
  const directIntentRef = useRef<DirectDepositIntent | null>(null);
  const lastDirectOwner = useRef<string | null>(null);
  const [directContinuation, setDirectContinuation] = useState<DirectDepositContinuation | null>(null);
  const directContinuationRef = useRef<DirectDepositContinuation | null>(null);
  const directDepositOpenRef = useRef(false);
  directDepositOpenRef.current = depositOpen;
  function rememberDirectIntent(intent: DirectDepositIntent | null) {
    directIntentRef.current = intent;
    setDirectIntent(intent);
  }
  function clearDirectIntent() {
    clearDirectDepositIntent(browserDirectDepositStorage(), directIntentRef.current);
    rememberDirectIntent(null);
    directContinuationRef.current = null;
    setDirectContinuation(null);
  }
  const [confirmation, setConfirmation] = useState<{ title: string; detail?: string; actionLabel: string; purpose?: "withdraw-create" } | null>(null);
  const pendingConfirmation = useRef<{ resolve: (approved: boolean) => void; timer: number } | null>(null);

  function settleConfirmation(approved: boolean, updateView = true) {
    const pending = pendingConfirmation.current;
    if (!pending) return;
    pendingConfirmation.current = null;
    window.clearTimeout(pending.timer);
    if (updateView) setConfirmation(null);
    pending.resolve(approved);
  }

  useEffect(() => {
    const cancel = () => settleConfirmation(false);
    router.events.on("routeChangeStart", cancel);
    const unsubscribe = subscribeAuthSessionInvalidation(cancel);
    return () => {
      router.events.off("routeChangeStart", cancel);
      unsubscribe();
      settleConfirmation(false, false);
    };
  }, [router.events]);

  function confirmOperation(title: string, detail: string | undefined, actionLabel: string, purpose?: "withdraw-create"): Promise<boolean> {
    if (pendingConfirmation.current) return Promise.resolve(false);
    return new Promise<boolean>((resolve) => {
      const timer = window.setTimeout(() => settleConfirmation(false), 120_000);
      pendingConfirmation.current = { resolve, timer };
      setConfirmation({ title, detail, actionLabel, purpose });
    });
  }
  const [walletHint, setWalletHint] = useState<string | null>(null);
  const [availableWallets, setAvailableWallets] = useState<WalletView[]>([]);
  const [proofState, setProofState] = useState<
    PreparedWalletProof | null
  >(null);
  const [proofAccepted, setProofAccepted] = useState(false);
  const [connectionPhase, setConnectionPhase] = useState<
    WalletConnectionPhase
  >("restoring");
  const [walletModalOpened, setWalletModalOpened] = useState(false);
  const bindingAttemptRef = useRef("");
  const transientAdminPayout = useRef(false);
  const [adminWalletDialogOpen, setAdminWalletDialogOpen] = useState(false);
  const [adminWalletError, setAdminWalletError] = useState<string | null>(null);
  const adminWalletAction = useRef(false);
  const [toasts, setToasts] = useState<
    {
      id: string;
      msg: string;
      kind: "success" | "error" | "info";
      frame?: "theme-border";
      createdAt: number;
    }[]
  >([]);

  const globalId = useAuthOwnerGlobalId();
  const authSession = useAuthSessionController();
  // Public flags never grant Admin access. Protected API checks remain server-owned.
  const canRenderAdminPage = Boolean(props.isAdmin) || (
    isDemoBackendMode() && authSession.status === "authenticated" &&
    authSession.context?.roles.includes("test_visual") === true
  );
  const { avatar: resolvedAvatar } = useAvatarPreference();
  const confirmedDirectOwner = authSession.status === "authenticated" &&
    authSession.context?.global_id === globalId ? String(globalId || "") : null;
  useEffect(() => {
    if (router.pathname.startsWith("/admin")) {
      if (directIntentRef.current) clearDirectIntent();
      directDepositOpenRef.current = false;
      setDepositOpen(false);
      return;
    }
    if (authSession.status === "anonymous") {
      if (directIntentRef.current) clearDirectIntent();
      lastDirectOwner.current = null;
      directDepositOpenRef.current = false;
      setDepositOpen(false);
      return;
    }
    if (!confirmedDirectOwner || !getAuthAuthorizationHeader()) return;
    if (lastDirectOwner.current && lastDirectOwner.current !== confirmedDirectOwner) {
      if (directIntentRef.current) clearDirectIntent();
      directDepositOpenRef.current = false;
      setDepositOpen(false);
    }
    lastDirectOwner.current = confirmedDirectOwner;
    const restored = loadDirectDepositIntent(browserDirectDepositStorage(), confirmedDirectOwner, window.location.hostname);
    if (restored) {
      rememberDirectIntent(restored);
      directDepositOpenRef.current = true;
      setDepositOpen(true);
    }
  }, [authSession.status, confirmedDirectOwner, router.pathname]);
  useEffect(() => subscribeAuthSessionInvalidation(() => {
    directContinuationRef.current = null;
    setDirectContinuation(null);
  }), []);


  const qc = useQueryClient();
  const {
    activeAdapterId,
    session: walletSession,
    restoreSettled,
    modalOpened: providerModalOpened,
    listWallets,
    prepareProof: prepareBindingProof,
    beginTonAccountLogin,
    beginAdminPayoutConnection,
    connect: connectWallet,
    bindWallet,
    disconnect: disconnectWallet,
    isUserRejected,
  } = useWalletProvider();
  const nativeBoot = useNativeWalletBootstrap();
  const nativeAddStarted = useRef(false);
  const nativeWalletNavigation = useRef(false);
  const [accountLogin, setAccountLogin] = useState<{
    challenge: TonAccountLoginChallenge; username?: string; revision: number; authorization: string | null;
  } | null>(null);
  const accountLoginPreparation = useRef(false);
  const connectionEndRevision = useRef(0);
  const accountLoginAttempt = useRef("");
  const [registrationProvider, setRegistrationProvider] = useState<"ton" | "telegram" | null>(null);
  const [registrationName, setRegistrationName] = useState("");
  const [registrationPending, setRegistrationPending] = useState(false);
  const [registrationError, setRegistrationError] = useState(false);
  const sessionConnected = Boolean(walletSession);
  const walletsMe = useProfileWallets(sessionConnected);
  const bindingTruthKnown = Boolean(walletsMe.data) && !walletsMe.isFetching && !walletsMe.isError;
  const currentWalletAction = useRef({
    owner: globalId, route: router.asPath, address: walletSession?.address ?? null,
    raw: walletSession?.raw ?? null, adapter: activeAdapterId, restored: restoreSettled, modalOpened: providerModalOpened,
  });
  currentWalletAction.current = {
    owner: globalId, route: router.asPath, address: walletSession?.address ?? null,
    raw: walletSession?.raw ?? null, adapter: activeAdapterId, restored: restoreSettled, modalOpened: providerModalOpened,
  };
  const walletLookup = useRef(0);
  useEffect(() => () => { walletLookup.current++; }, [globalId, walletSession, router.asPath]);
  const boundSessionWallet = useMemo(
    () => (walletsMe.data?.wallets || []).find((wallet) => (
      wallet.is_active
      && wallet.proof_verified
      && sameTonAddress(wallet.wallet_address, walletSession?.address)
    )) || null,
    [walletSession?.address, walletsMe.data?.wallets],
  );
  const hasBoundWallet = Boolean(boundSessionWallet);
  // A stored server binding alone is not a live TonConnect session.
  const walletConnected = Boolean(walletSession && boundSessionWallet);
  const isAdminRoute = router.pathname.startsWith("/admin");
  const adminHeaderNavigation = isAdminRoute && canRenderAdminPage && authSession.status === "authenticated";
  const adminPayoutWalletAllowed = (router.pathname === "/admin" || router.pathname.startsWith("/admin/")) && Boolean(props.isAdmin)
    && authSession.status === "authenticated" && Boolean(authSession.context)
    && authSession.context?.global_id === globalId;
  const payoutWalletSessionRevision = getAuthSessionRevision();
  const currentAdminPayoutContext = useRef({ route: router.pathname, allowed: adminPayoutWalletAllowed });
  currentAdminPayoutContext.current = { route: router.pathname, allowed: adminPayoutWalletAllowed };
  useEffect(() => {
    setAdminWalletDialogOpen(false);
    setAdminWalletError(null);
  }, [router.pathname, globalId, adminPayoutWalletAllowed, payoutWalletSessionRevision]);
  // Admin palette owns only its explicitly scoped material, independent of USER attributes.
  useEffect(() => {
    if (!isAdminRoute) return;
    const root = document.documentElement;
    const id = root.getAttribute("data-admin-active-color-theme-id");
    const accent = root.style.getPropertyValue("--efhc-admin-palette-accent");
    root.setAttribute("data-admin-active-color-theme-id", customization.colorThemeId);
    root.style.setProperty("--efhc-admin-palette-accent", getColorThemeDefinition(customization.colorThemeId).accent);
    return () => {
      if (id === null) root.removeAttribute("data-admin-active-color-theme-id");
      else root.setAttribute("data-admin-active-color-theme-id", id);
      if (accent) root.style.setProperty("--efhc-admin-palette-accent", accent);
      else root.style.removeProperty("--efhc-admin-palette-accent");
    };
  }, [isAdminRoute, customization.colorThemeId]);
  const appMode: InterfaceAppMode = isAdminRoute ? "admin" : "user";

  const [bottomNavViewportHeight, setBottomNavViewportHeight] = useState<
    number | null
  >(null);
  const bottomNavElementRef = useRef<HTMLElement | null>(null);
  const themePage = getThemePageDescriptor(router.pathname);
  const shellBottomPadding = isAdminRoute
    ? "var(--efhc-safe-bottom)"
    // The measured nav height is already reserved by marginBottom below.
    // Keep only the content gap here, rather than reserving the nav twice.
    : "calc(.5rem + var(--efhc-pwa-floating-height, 0px))";

  useEffect(() => {
    if (isAdminRoute) {
      setBottomNavViewportHeight(null);
      return;
    }
    const nav = bottomNavElementRef.current;
    const main = nav?.closest(".efhc-independent-shell")?.querySelector<HTMLElement>("#efhc-main-content");
    if (!nav || !main) return;
    const stage = main.querySelector<HTMLElement>(".efhc-energy-stage[data-energy-mobile-stage]");

    let animationFrame = 0;
    const syncBottomNavViewport = () => {
      cancelAnimationFrame(animationFrame);
      animationFrame = requestAnimationFrame(() => {
        const page = main.getBoundingClientRect();
        const inset = getComputedStyle(main);
        const px = (value: string) => Number.parseFloat(value) || 0;
        const card = stage?.getBoundingClientRect();
        const left = card && card.width > 0 ? card.left : page.left + px(inset.borderLeftWidth) + px(inset.paddingLeft);
        const right = card && card.width > 0 ? card.right : page.right - px(inset.borderRightWidth) - px(inset.paddingRight);
        const navBounds = nav.getBoundingClientRect();
        if (right > left && navBounds.width > 0) {
          const width = `${Math.round((right - left) * 100) / 100}px`;
          const offset = `${Math.round((left - navBounds.left) * 100) / 100}px`;
          if (nav.style.getPropertyValue("--efhc-user-bottom-nav-width") !== width)
            nav.style.setProperty("--efhc-user-bottom-nav-width", width);
          if (nav.style.getPropertyValue("--efhc-user-bottom-nav-left") !== offset)
            nav.style.setProperty("--efhc-user-bottom-nav-left", offset);
          nav.dataset.navWidthAligned = "true";
        }
        const height = nav.getBoundingClientRect().height;
        if (height <= 0) return;
        const roundedHeight = Math.ceil(height * 100) / 100;
        setBottomNavViewportHeight((current) => (
          current !== null && Math.abs(current - roundedHeight) < 0.25
            ? current
            : roundedHeight
        ));
      });
    };

    syncBottomNavViewport();
    const observer = typeof ResizeObserver === "undefined"
      ? null
      : new ResizeObserver(syncBottomNavViewport);
    observer?.observe(nav);
    observer?.observe(main);
    if (stage) observer?.observe(stage);
    window.addEventListener("resize", syncBottomNavViewport, { passive: true });
    return () => {
      cancelAnimationFrame(animationFrame);
      observer?.disconnect();
      window.removeEventListener("resize", syncBottomNavViewport);
    };
  }, [isAdminRoute, router.pathname]);

  const avatarUrl = resolvedAvatar.kind === "image" ? resolvedAvatar.src : null;
  const avatarEnergyVariant = resolvedAvatar.kind === "icon" ? resolvedAvatar.icon : null;
  const username =
    props.snapshot?.profile?.username || props.telegramName || "";
  const level = getUserLevel(
    props.snapshot?.profile?.total_generated_kwh || "0",
  );

  useEffect(() => {
    if (!restoreSettled) {
      setConnectionPhase("restoring");
      return;
    }
    if (!walletSession) {
      bindingAttemptRef.current = "";
      setConnectionPhase("disconnected");
      setProofAccepted(false);
      return;
    }
    if (hasBoundWallet) {
      setConnectionPhase("connected");
      setProofAccepted(true);
      setWalletHint(t("wallet.session_restored"));
      return;
    }
    // A temporary read gap is not evidence that an existing account binding
    // needs a new proof or a replacement SDK session.
    if (!bindingTruthKnown) {
      setConnectionPhase("restoring");
      setWalletHint(t("wallet.connection_waiting"));
      return;
    }
    // A payment-only transport may legitimately be different from every
    // account binding. Keep it connected; only explicit binding requests proof.
    setConnectionPhase("connected");
    setProofAccepted(false);
    setWalletHint(t("wallet.session_connected"));
  }, [bindingTruthKnown, hasBoundWallet, restoreSettled, t, walletSession]);

  useEffect(() => {
    setWalletModalOpened(providerModalOpened);
  }, [providerModalOpened]);

  // An explicit SDK cancellation/error ends the pending connection, not
  // a financial action. A wallet-selected handoff is not cancellation.
  useEffect(() => subscribeTonConnectConnectionEnd(end => {
    connectionEndRevision.current++;
    if (activeAdapterId !== "tonconnect") return;
    if (!accountLogin && !accountLoginPreparation.current && connectionPhase !== "connecting" && !directIntentRef.current) return;
    setAccountLogin(null);
    clearPendingTonProof(browserTonProofStorage());
    if (directIntentRef.current) clearDirectIntent();
    setProofState(null);
    setWalletModalOpened(false);
    setConnectionPhase(walletSession ? "connected" : end === "cancelled" ? "rejected" : "error");
    setWalletHint(end === "cancelled" ? t("wallet.connection_rejected") : t("wallet.connection_failed"));
  }), [accountLogin, activeAdapterId, connectionPhase, t, walletSession]);

  useEffect(() => {
    listWallets()
      .then(setAvailableWallets)
      .catch(() => setAvailableWallets([]));
  }, [activeAdapterId, listWallets]);

  // On Android a wallet handoff can recreate this WebView. Restore only the
  // same-tab, same-owner, still-valid server challenge before attempting to
  // cryptographically bind the SDK-restored wallet; never trust this as proof.
  useEffect(() => {
    if (accountLogin || accountLoginPreparation.current || transientAdminPayout.current) return;
    if (!globalId || !restoreSettled || !walletSession || hasBoundWallet
      || proofState || !bindingTruthKnown || activeAdapterId !== "tonconnect") return;
    if (!confirmedDirectOwner || !getAuthAuthorizationHeader()) return;
    const signed = recoverSignedBindingProof(walletSession.raw, window.location.hostname);
    const pending = loadPendingTonProof(browserTonProofStorage(), String(globalId), window.location.hostname);
    const recovered = signed ?? pending;
    if (!recovered) return;
    setProofState(recovered);
    setWalletHint(t("wallet.proof_verifying"));
  }, [accountLogin, activeAdapterId, bindingTruthKnown, confirmedDirectOwner, globalId, hasBoundWallet, proofState, restoreSettled, t, walletSession]);

  // Acquire TON Proof only for the explicit wallet connection action below.
  // Background refreshes while a wallet is connecting would replace its
  // challenge and make the signed envelope fail server verification.

  useEffect(() => {
    if (
      accountLogin || accountLoginPreparation.current
      || transientAdminPayout.current
      || !walletSession
      || !proofState
      || hasBoundWallet
      || !bindingTruthKnown
    ) {
      return;
    }
    // The restored SDK transport may arrive before its TON Proof connect item.
    // Do not consume the server challenge against an incomplete wallet object.
    if (activeAdapterId === "tonconnect"
      && !(walletSession.raw as { connectItems?: { tonProof?: { proof?: unknown } } } | null)
        ?.connectItems?.tonProof?.proof) return;
    if (!confirmedDirectOwner || !getAuthAuthorizationHeader()) return;
    const signed = recoverSignedBindingProof(walletSession.raw, window.location.hostname);
    const effectiveProof = signed ?? proofState;
    const proofKey = String(
      (effectiveProof.value as { payload_token?: unknown } | null)
        ?.payload_token ?? "proof",
    );
    const expectedSignedPayload = String((effectiveProof.value as { ton_proof_payload?: unknown } | null)?.ton_proof_payload ?? "");
    const bindOwner = confirmedDirectOwner;
    const bindAddress = walletSession.address;
    const bindRevision = getAuthSessionRevision();
    const bindAuthorization = getAuthAuthorizationHeader();
    const bindCurrent = () => Boolean(bindAuthorization && getAuthAuthorizationHeader() === bindAuthorization
      && getAuthSessionRevision() === bindRevision && String(currentWalletAction.current.owner) === bindOwner
      && currentWalletAction.current.adapter === activeAdapterId
      && sameTonAddress(currentWalletAction.current.address, bindAddress)
      && (activeAdapterId !== "tonconnect" || String((currentWalletAction.current.raw as {
        connectItems?: { tonProof?: { proof?: { payload?: unknown } } };
      } | null)?.connectItems?.tonProof?.proof?.payload ?? "") === expectedSignedPayload));
    const challenge = bindingChallengeId(effectiveProof, window.location.hostname);
    const attemptKey = [
      bindOwner,
      bindRevision,
      activeAdapterId,
      walletSession.address,
      proofKey,
    ].join(":");
    if (bindingAttemptRef.current === attemptKey) return;
    bindingAttemptRef.current = attemptKey;

    if (globalId) {
      qc.invalidateQueries({
        queryKey: queryKeys.profile.wallets(globalId),
      }).catch(() => undefined);
    }
    setConnectionPhase("verifying");
    setWalletHint(t("wallet.proof_verifying"));
    bindWallet(effectiveProof)
      .then((bound) => {
        if (!bindCurrent()) return;
        clearPendingTonProof(browserTonProofStorage());
        if (!bound?.is_connected || !sameTonAddress(bound.wallet_address, bindAddress)) {
          if (directIntentRef.current?.challenge === challenge && challenge) clearDirectIntent();
          setConnectionPhase("error");
          setWalletHint(t("wallet.restore_requires_proof"));
          return;
        }
        const draft = directIntentRef.current;
        const restored = loadDirectDepositIntent(browserDirectDepositStorage(), bindOwner, window.location.hostname);
        if (challenge && draft && restored?.id === draft.id && restored.challenge === challenge
          && draft.challenge === challenge && directDepositOpenRef.current
          && !currentWalletAction.current.route.startsWith("/admin")) {
          const grant = { intent: restored, address: bindAddress, revision: bindRevision };
          directContinuationRef.current = grant;
          setDirectContinuation(grant);
        }
        setWalletModalOpened(false);
        reconcileTelegramNativeButtons();
        setProofAccepted(true);
        const connected = observedLegacyWallet(walletSession?.raw);
        if (connected && nativeBoot.ready) void nativeBoot.ready.recordObserved({ ...connected, slotId: nativeBoot.ready.launch.slotId });
        setConnectionPhase("connected");
        setWalletHint(t("wallet.proof_received"));
        toast(t("wallet.proof_received"), "success");
        if (globalId) {
          qc.invalidateQueries({
            queryKey: queryKeys.profile.wallets(globalId),
          }).catch(() => undefined);
        }
      })
      .catch(() => {
        if (!bindCurrent()) return;
        clearPendingTonProof(browserTonProofStorage());
        if (directIntentRef.current?.challenge === challenge && challenge) clearDirectIntent();
        setConnectionPhase("error");
        setWalletHint(t("wallet.proof_failed"));
      });
  }, [
    accountLogin,
    activeAdapterId,
    bindWallet,
    confirmedDirectOwner,
    nativeBoot.ready,
    bindingTruthKnown,
    hasBoundWallet,
    proofState,
    props.telegramProviderId,
    qc,
    t,
    walletSession,
  ]);

  useEffect(() => {
    reconcileTelegramNativeButtons();
  }, [depositOpen, walletModalOpened]);


  function toast(
    msg: string,
    kind: "success" | "error" | "info" = "info",
    frame?: "theme-border",
  ) {
    if (!msg || !props.settings.toasts_enabled) return;
    if (kind === "success") {
      hapticSuccess(props.settings.haptics_enabled);
    }
    if (kind === "error") hapticError(props.settings.haptics_enabled);
    const createdAt = Date.now();
    const id = `${createdAt}:${Math.random().toString(16).slice(2)}`;
    setToasts((prev) => {
      const duplicate = prev.some(
        (item) =>
          item.msg === msg &&
          item.kind === kind &&
          item.frame === frame &&
          createdAt - item.createdAt < 2500,
      );
      if (duplicate) return prev;
      return [...prev, { id, msg, kind, frame, createdAt }].slice(-3);
    });
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, kind === "error" ? 6500 : 4200);
  }

  useEffect(() => {
    const onExportFeedback = (event: Event) => {
      const detail = (event as CustomEvent<JournalExportFeedback>).detail;
      if (!detail || (detail.role === "admin") !== isAdminRoute) return;
      if (detail.stage !== "waiting" && detail.stage !== "sent") return;
      const message = isAdminRoute
        ? (detail.stage === "waiting" ? "Ожидайте файл в Telegram." : "Файл отправлен в Telegram.")
        : t(detail.stage === "waiting" ? "history.export_telegram_wait" : "history.export_telegram_sent");
      toast(message, detail.stage === "waiting" ? "info" : "success", "theme-border");
    };
    window.addEventListener(JOURNAL_EXPORT_FEEDBACK, onExportFeedback);
    return () => window.removeEventListener(JOURNAL_EXPORT_FEEDBACK, onExportFeedback);
  });

  async function confirm(
    kind:
      | "purchase"
      | "withdraw"
      | "convert"
      | "watch_ad"
      | "generic"
      | "journal-export",
    title: string,
    detail?: string,
    actionLabel = t("exchange.interactive_confirm"),
    purpose?: "withdraw-create",
  ): Promise<boolean> {
    if (kind === "journal-export") return await confirmOperation(title, detail, actionLabel, purpose);
    if (kind === "watch_ad") return true;
    if (!props.settings.confirm_actions) return true;
    const gate = {
      purchase: props.settings.confirm_purchase,
      withdraw: props.settings.confirm_withdraw,
      convert: props.settings.confirm_convert,
      generic: true,
    }[kind];
    if (!gate) return true;
    return await confirmOperation(title, detail, actionLabel, purpose);
  }

  const bottom = [
    {
      href: "/",
      key: "nav.energy",
      visualLabel: "Energy",
      kind: "energy" as const,
    },
    {
      href: "/panels",
      key: "nav.panels",
      visualLabel: "Panels",
      kind: "panels" as const,
    },
    {
      href: "/exchange",
      key: "nav.exchange",
      visualLabel: "Exchange",
      kind: "exchange" as const,
    },
    {
      href: "/tasks",
      key: "nav.tasks",
      visualLabel: "Tasks",
      kind: "tasks" as const,
    },
    {
      href: "/referrals",
      key: "nav.referrals",
      visualLabel: "Referrals",
      kind: "referrals" as const,
    },
    {
      href: "/ranks",
      key: "nav.ranks",
      visualLabel: "Ranks",
      kind: "ranks" as const,
    },
  ];

  const onTap = (kind: "tap" | "nav") => {
    if (props.settings.sfx_enabled) {
      void import("../lib/sfx").then(({ playSfx }) => {
        playSfx(
          kind,
          props.settings.sfx_enabled,
          props.settings.sfx_volume,
        );
      });
    }
    if (kind === "nav") {
      hapticSelection(props.settings.haptics_enabled);
      return;
    }
    hapticTap(props.settings.haptics_enabled);
  };

  function captureWalletActionScope() {
    const snapshot = currentWalletAction.current;
    const revision = getAuthSessionRevision();
    const authorization = getAuthAuthorizationHeader();
    const stillCurrent = () => getAuthSessionRevision() === revision
      && getAuthAuthorizationHeader() === authorization
      && currentWalletAction.current.owner === snapshot.owner
      && currentWalletAction.current.route === snapshot.route;
    const sameTransport = () => stillCurrent()
      && currentWalletAction.current.restored
      && !currentWalletAction.current.modalOpened
      && currentWalletAction.current.adapter === snapshot.adapter
      && currentWalletAction.current.address === snapshot.address
      && currentWalletAction.current.raw === snapshot.raw;
    return { authorization, stillCurrent, sameTransport };
  }

  async function confirmWalletReplacement(scope: ReturnType<typeof captureWalletActionScope>) {
    if (!scope.sameTransport()) return false;
    const label = t("portal.browser_shop.change_wallet");
    // Deliberate replacement is mandatory even when optional financial
    // confirmations are disabled. Do not alter the SDK before this decision.
    const approved = await confirmOperation(label, t("wallet.disconnect_session"), label);
    return approved && scope.sameTransport();
  }

  // An explicit account login is separate from a signed-in user's wallet binding.
  async function openWalletLogin(name?: string) {
    if (accountLoginPreparation.current || authSession.status === "authenticating"
      || authSession.status === "restoring" || getTelegramInitData()
      || !restoreSettled || providerModalOpened) return;
    // Existing native sessions must use the binding path, never switch account here.
    if (authSession.context && ["telegram", "ton"].includes(authSession.context.provider)) return;
    if (connectionPhase === "connecting" || connectionPhase === "verifying") return;
    accountLoginPreparation.current = true;
    const endRevision = connectionEndRevision.current;
    const revision = getAuthSessionRevision();
    const authorization = getAuthAuthorizationHeader();
    const scope = captureWalletActionScope();
    const stillCurrent = () => scope.stillCurrent() && !getTelegramInitData();
    try {
      if (!scope.sameTransport()) return;
      if (walletSession && !await confirmWalletReplacement(scope)) return;
      if (!stillCurrent() || !scope.sameTransport()) return;
      setProofState(null);
      clearPendingTonProof(browserTonProofStorage());
      bindingAttemptRef.current = "";
      setAccountLogin(null);
      const challenge = await beginTonAccountLogin(stillCurrent);
      if (!stillCurrent() || connectionEndRevision.current !== endRevision) return;
      accountLoginAttempt.current = "";
      setAccountLogin({ challenge, username: name, revision, authorization });
      setRegistrationProvider(null);
      setRegistrationName("");
      setRegistrationError(false);
    } catch {
      setRegistrationError(true);
      toast(t("wallet.connection_failed"), "error");
    } finally {
      accountLoginPreparation.current = false;
    }
  }

  useEffect(() => {
    if (!accountLogin || !walletSession || activeAdapterId !== "tonconnect") return;
    if (getAuthSessionRevision() !== accountLogin.revision
      || getAuthAuthorizationHeader() !== accountLogin.authorization || getTelegramInitData()) {
      setAccountLogin(null);
      return;
    }
    let proof: Record<string, unknown> | null;
    try { proof = buildTonAccountLoginProof(walletSession.raw, accountLogin.challenge); }
    catch { setAccountLogin(null); setWalletHint(t("wallet.proof_failed")); return; }
    if (!proof || accountLoginAttempt.current === accountLogin.challenge.challenge_id) return;
    accountLoginAttempt.current = accountLogin.challenge.challenge_id;
    const attempt = accountLogin;
    void authSession.loginTon(proof, attempt.username).then(() => {
      setAccountLogin(null);
      setRegistrationProvider(null);
      setRegistrationName("");
    }).catch((error: unknown) => {
      setAccountLogin(null);
      const body = (error as { payload?: { detail?: { details?: { reason?: unknown } } } } | null)?.payload;
      if (body?.detail?.details?.reason === "USERNAME_REQUIRED") {
        // This challenge has been consumed: only a new explicit proof may register.
        setRegistrationProvider("ton");
        setRegistrationName("");
        setRegistrationError(false);
      } else {
        setWalletHint(t("wallet.proof_failed"));
      }
    });
  }, [accountLogin, activeAdapterId, authSession.loginTon, walletSession, t]);

  useEffect(() => {
    if (!accountLogin) return;
    const delay = Math.max(0, Date.parse(accountLogin.challenge.expires_at) - Date.now());
    const timer = window.setTimeout(() => setAccountLogin(current => current === accountLogin ? null : current), delay);
    return () => window.clearTimeout(timer);
  }, [accountLogin]);

  useEffect(() => {
    if (getTelegramInitData() && authSession.errorCode === "USERNAME_REQUIRED") {
      setRegistrationProvider("telegram");
    }
    if (authSession.status === "authenticated" && authSession.context?.provider === "telegram") {
      setRegistrationProvider(null);
      setRegistrationName("");
    }
  }, [authSession.errorCode, authSession.status, authSession.context?.provider]);

  async function submitRegistrationName() {
    const name = registrationName.trim();
    if (!name || registrationPending) return;
    setRegistrationPending(true);
    setRegistrationError(false);
    try {
      if (registrationProvider === "telegram") {
        await authSession.loginTelegram(name);
        setRegistrationProvider(null);
        setRegistrationName("");
      } else if (registrationProvider === "ton") {
        await openWalletLogin(name);
      }
    } catch {
      setRegistrationError(true);
    } finally {
      setRegistrationPending(false);
    }
  }

  function openProfile(section?: "wallet" | "history") {
    const query = section ? { section } : undefined;
    void router.push({ pathname: "/web-profile", query });
  }

  // Only a fresh, authorized binding challenge ends transient payout mode.
  const prepareProof = async () => {
    const authorization = getAuthAuthorizationHeader();
    const prepared = await prepareBindingProof();
    if (prepared && authorization && getAuthAuthorizationHeader() === authorization) {
      transientAdminPayout.current = false;
    }
    return prepared;
  };

  async function openAdminPayoutWallet(replace = false) {
    const authorization = getAuthAuthorizationHeader();
    const route = currentAdminPayoutContext.current.route;
    const scope = captureWalletActionScope();
    const stillCurrent = () => Boolean(authorization && getAuthAuthorizationHeader() === authorization
      && scope.stillCurrent() && currentAdminPayoutContext.current.allowed
      && currentAdminPayoutContext.current.route === route);
    if (!props.isAdmin || authSession.status !== "authenticated" || !authSession.context
      || authSession.context.global_id !== globalId || !stillCurrent()
      || accountLogin || accountLoginPreparation.current || connectionPhase === "verifying") {
      throw new Error("ADMIN_PAYOUT_WALLET_UNAVAILABLE");
    }
    if (!scope.sameTransport()) throw new Error("ADMIN_PAYOUT_WALLET_UNAVAILABLE");
    if (replace && activeAdapterId === "tonconnect" && walletSession) {
      if (!await confirmWalletReplacement(scope)) return;
      if (!stillCurrent() || !scope.sameTransport()) return;
    }
    transientAdminPayout.current = true;
    // An explicit payout transport must not consume a stale binding challenge.
    // This protection survives a return to USER until an explicit binding proof.
    clearPendingTonProof(browserTonProofStorage());
    setProofState(null);
    if (replace && activeAdapterId === "tonconnect" && walletSession) {
      await disconnectWallet();
      if (!stillCurrent()) throw new Error("ADMIN_PAYOUT_WALLET_UNAVAILABLE");
    }
    await beginAdminPayoutConnection(stillCurrent);
  }

  async function connectHeaderPayoutWallet(replace = false) {
    if (!adminPayoutWalletAllowed || adminWalletAction.current) return;
    adminWalletAction.current = true;
    const authorization = getAuthAuthorizationHeader();
    const route = currentAdminPayoutContext.current.route;
    setAdminWalletDialogOpen(false);
    setAdminWalletError(null);
    try {
      await openAdminPayoutWallet(replace);
    } catch (error) {
      if (currentAdminPayoutContext.current.allowed && currentAdminPayoutContext.current.route === route
          && authorization && getAuthAuthorizationHeader() === authorization) {
        setAdminWalletError(t(isUserRejected(error) ? "wallet.connection_rejected" : "wallet.connection_failed"));
        setAdminWalletDialogOpen(true);
      }
    } finally {
      adminWalletAction.current = false;
    }
  }

  function openHeaderAdminPayoutWallet() {
    if (!adminPayoutWalletAllowed || adminWalletAction.current) return;
    if (activeAdapterId === "tonconnect" && walletSession) {
      setAdminWalletError(null);
      setAdminWalletDialogOpen(true);
    } else {
      void connectHeaderPayoutWallet();
    }
  }

  async function nativeScopeOptions(direct = false) {
    if (!globalId || authSession.status !== "authenticated" || authSession.context?.global_id !== globalId
      || isDemoGuestSession() || (direct ? router.pathname.startsWith("/admin") : props.isAdmin || router.pathname !== "/web-profile")) return null;
    const revision = getAuthSessionRevision();
    const authorization = getAuthAuthorizationHeader();
    if (!authorization) return null;
    const scope = { globalId: String(globalId), revision: String(revision) };
    const walletAction = captureWalletActionScope();
    const currentScope = () => getAuthSessionRevision() === revision
      && getAuthAuthorizationHeader() === authorization && walletAction.sameTransport() ? scope : null;
    const profile = await getProfileWallets<WalletsMeOut>();
    if (!currentScope()) return null;
    return { scope, currentScope, bindings: verifiedNativeWalletAddresses(profile.wallets),
      local: window.localStorage, session: window.sessionStorage };
  }

  async function selectNativeWalletSession(address: string) {
    if (nativeWalletNavigation.current || providerModalOpened || !restoreSettled
      || accountLogin || connectionPhase === "verifying" || connectionPhase === "connecting") return;
    const canonical = canonicalNativeWalletAddress(address);
    if (!canonical || sameTonAddress(canonical, walletSession?.address)) return;
    nativeWalletNavigation.current = true;
    try {
      const options = await nativeScopeOptions();
      if (options && await requestNativeSelectWallet({ ...options, address: canonical })
        && options.currentScope()) { window.location.reload(); return; }
      toast(t("wallet.connection_failed"), "info");
    } catch { toast(t("wallet.connection_failed"), "error"); }
    finally { nativeWalletNavigation.current = false; }
  }

  const retainedWalletAddresses = useMemo(() => {
    if (!globalId || authSession.status !== "authenticated" || authSession.context?.global_id !== globalId
      || props.isAdmin || isDemoGuestSession() || typeof window === "undefined" || !bindingTruthKnown) return [];
    try {
      const scope = { globalId: String(globalId), revision: String(getAuthSessionRevision()) };
      const bindings = verifiedNativeWalletAddresses(walletsMe.data?.wallets ?? []);
      const registry = createNativeWalletRegistry({ scope, currentScope: () => scope, bindings, local: window.localStorage });
      return registry.list().flatMap(slot => slot.address && bindings.has(slot.address) ? [slot.address] : []);
    } catch { return []; }
  }, [globalId, authSession.status, authSession.context?.global_id, props.isAdmin, bindingTruthKnown, walletsMe.data]);

  async function openWalletConnect(mode: "binding" | "execution_fallback" = "binding", allowSessionReplacement = true, showNotices = allowSessionReplacement, directDraft: DirectDepositIntent | null = null) {
    if (accountLogin || accountLoginPreparation.current || providerModalOpened) return;
    if (!restoreSettled) { openProfile("wallet"); return; }
    // Display identity can survive offline; it is not an API credential.
    // Do not disconnect an existing wallet or request proof during auth recovery.
    if (authSession.status !== "authenticated" || !authSession.context
      || authSession.context.global_id !== globalId || !getAuthAuthorizationHeader()) {
      setWalletHint(t("wallet.connection_failed"));
      if (showNotices) toast(t("wallet.connection_failed"), "error");
      return;
    }
    // A deposit is not permission to disconnect a live wallet session.
    if (walletSession && !allowSessionReplacement) {
      setWalletHint(t("wallet.primary_mismatch"));
      toast(t("wallet.primary_mismatch"), "info");
      return;
    }
    // Only an explicitly selected execution fallback may skip TON Proof.
    const bindingMode = mode !== "execution_fallback";
    const scope = captureWalletActionScope();
    if (!scope.sameTransport()) return;
    const bindingKnown = () => {
      const state = qc.getQueryState(queryKeys.profile.wallets(globalId));
      return state?.status === "success" && state.fetchStatus === "idle" && Boolean(state.data);
    };
    if (bindingMode && !bindingKnown()) {
      setWalletHint(t("wallet.connection_waiting"));
      return;
    }
    // The explicit native Wallet Add action reserves a new SDK storage slot
    // and reloads this document. Never disconnect the existing session.
    if (walletSession && bindingMode && allowSessionReplacement && router.pathname === "/web-profile"
      && !props.isAdmin && !isDemoGuestSession() && activeAdapterId === "tonconnect") {
      if (nativeWalletNavigation.current) return;
      nativeWalletNavigation.current = true;
      try {
        const options = await nativeScopeOptions();
        const current = observedLegacyWallet(walletSession.raw);
        if (options && current && await requestNativeAddWallet({
          ...options, currentWallet: { ...current, slotId: nativeBoot.ready?.launch.slotId ?? current.slotId },
        }) && options.currentScope()) { window.location.reload(); return; }
        if (showNotices) toast(t("wallet.connection_failed"), "error");
      } catch { if (showNotices) toast(t("wallet.connection_failed"), "error"); }
      finally { nativeWalletNavigation.current = false; }
      return;
    }
    if (walletSession && bindingMode && !await confirmWalletReplacement(scope)) return;
    if (!scope.sameTransport() || (bindingMode && !bindingKnown())) return;
    reconcileTelegramNativeButtons();
    setWalletModalOpened(true);
    setConnectionPhase("connecting");
    setWalletHint(t("wallet.connection_waiting"));
    // Acquire and validate a fresh challenge BEFORE any destructive SDK
    // session replacement. A failed preflight must preserve the live wallet.
    const authorization = scope.authorization;
    const prepared = bindingMode
      ? await prepareProof().catch(() => null)
      : null;
    if (bindingMode && !prepared) {
      if (directDraft && directIntentRef.current?.id === directDraft.id) clearDirectIntent();
      setWalletModalOpened(false);
      reconcileTelegramNativeButtons();
      setConnectionPhase("error");
      setWalletHint(t("wallet.connection_failed"));
      if (showNotices) toast(t("wallet.connection_failed"), "error");
      return;
    }
    if (!authorization || !scope.sameTransport() || (bindingMode && !bindingKnown())) {
      if (directDraft && directIntentRef.current?.id === directDraft.id) clearDirectIntent();
      setWalletModalOpened(false);
      reconcileTelegramNativeButtons();
      setConnectionPhase("error");
      setWalletHint(t("wallet.connection_failed"));
      if (showNotices) toast(t("wallet.connection_failed"), "error");
      return;
    }
    // Only the explicit Wallet connect action may replace a live SDK
    // session. Persistent verified server bindings are never deleted here.
    if (walletSession && bindingMode) {
      try {
        await disconnectWallet();
      } catch {
        setWalletModalOpened(false);
        reconcileTelegramNativeButtons();
        setConnectionPhase("error");
        setWalletHint(t("wallet.connection_failed"));
        if (showNotices) toast(t("wallet.connection_failed"), "error");
        return;
      }
      bindingAttemptRef.current = "";
      setProofAccepted(false);
    }
    if (!scope.stillCurrent()) {
      setWalletModalOpened(false);
      setConnectionPhase("error");
      reconcileTelegramNativeButtons();
      return;
    }
    if (directDraft && bindingMode) {
      const challenge = bindingChallengeId(prepared, window.location.hostname);
      const next = challenge && setDirectDepositChallenge(browserDirectDepositStorage(), directDraft, challenge);
      if (!next || directIntentRef.current?.id !== directDraft.id || !directDepositOpenRef.current) {
        if (directIntentRef.current?.id === directDraft.id) clearDirectIntent();
        setWalletModalOpened(false);
        setConnectionPhase("error");
        return;
      }
      rememberDirectIntent(next);
    }
    setProofState(prepared);
    if (!bindingMode) {
      // Existing verified primary needs transport only. Never consume an
      // old proof challenge if the customer picks a different payer.
      transientAdminPayout.current = true;
      clearPendingTonProof(browserTonProofStorage());
    }
    if (bindingMode) {
      savePendingTonProof(
        browserTonProofStorage(), String(globalId || ""),
        window.location.hostname, prepared,
      );
    }
    // Connection and cryptographic owner verification remain separate.
    // The official TonConnect UI owns wallet selection and return/deep links.
    setWalletHint(prepared
      ? t("wallet.proof_ready")
      : bindingMode
        ? t("wallet.restore_requires_proof")
        : t("wallet.connection_ready"));
    try {
      if (bindingMode) await connectWallet();
      else await beginAdminPayoutConnection(scope.stillCurrent);
      // openModal resolves when opened, not when a wallet is connected.
      // React hooks + backend TON Proof determine connection state.
    } catch (error) {
      clearPendingTonProof(browserTonProofStorage());
      if (directDraft && directIntentRef.current?.id === directDraft.id) clearDirectIntent();
      setWalletModalOpened(false);
      reconcileTelegramNativeButtons();
      setConnectionPhase(isUserRejected(error) ? "rejected" : "error");
      const key = isUserRejected(error)
        ? "wallet.connection_rejected" : "wallet.connection_failed";
      setWalletHint(t(key));
      if (showNotices) toast(t(key), isUserRejected(error) ? "info" : "error");
    }
  }

  async function openDirectDepositWallet(mode: "binding" | "execution_fallback", amount: string) {
    if (!confirmedDirectOwner || !getAuthAuthorizationHeader() || !depositOpen || !restoreSettled
      || router.pathname.startsWith("/admin") || providerModalOpened
      || nativeWalletNavigation.current || accountLogin || accountLoginPreparation.current) return;
    if (!walletSession && (mode === "execution_fallback" || isDemoGuestSession())) {
      await openWalletConnect(mode, false, false);
      return;
    }
    if (!bindingTruthKnown) return;
    const scope = captureWalletActionScope();
    if (!scope.sameTransport()) return;
    const host = window.location.hostname;
    const prior = directIntentRef.current;
    const signed = walletSession ? recoverSignedBindingProof(walletSession.raw, host) : null;
    const nonce = bindingChallengeId(signed, host);
    if (walletSession && !hasBoundWallet && prior?.owner === confirmedDirectOwner
      && prior.amount === amount && prior.challenge === nonce && nonce) {
      transientAdminPayout.current = false;
      setProofState(signed);
      setWalletHint(t("wallet.proof_verifying"));
      return;
    }
    const pendingProof = walletSession && !hasBoundWallet
      ? loadPendingTonProof(browserTonProofStorage(), confirmedDirectOwner, host) : null;
    clearDirectIntent();
    const draft = startDirectDepositIntent(browserDirectDepositStorage(), confirmedDirectOwner, host, amount);
    if (!draft) {
      // Storage/privacy failure cannot disable the normal first-wallet chooser.
      // No durable intent means no automatic payment continuation.
      if (!walletSession) await openWalletConnect("binding", false, false);
      else if (nonce && signed && !hasBoundWallet && (!pendingProof || bindingChallengeId(pendingProof, host) === nonce)) {
        transientAdminPayout.current = false;
        setProofState(signed);
      }
      return;
    }
    rememberDirectIntent(draft);
    if (nonce && signed && bindingChallengeId(pendingProof, host) === nonce
      && !bindingAttemptRef.current.endsWith(":" + String((signed.value as { payload_token?: unknown }).payload_token))) {
      const linked = setDirectDepositChallenge(browserDirectDepositStorage(), draft, nonce);
      if (linked) {
        rememberDirectIntent(linked);
        transientAdminPayout.current = false;
        setProofState(signed);
        setWalletHint(t("wallet.proof_verifying"));
        return;
      }
    }
    if (!walletSession) {
      await openWalletConnect("binding", false, false, draft);
      return;
    }
    // A live but unverified wallet is neither a primary mismatch nor
    // permission to disconnect. Keep its SDK storage; reserve a fresh slot.
    nativeWalletNavigation.current = true;
    try {
      const options = await nativeScopeOptions(true);
      const observed = observedLegacyWallet(walletSession.raw);
      const current = observed && { ...observed, slotId: nativeBoot.ready?.launch.slotId ?? observed.slotId };
      const reserved = options && current && options.bindings.has(current.address)
        ? await requestNativeAddWallet({ ...options, currentWallet: current })
        : options && await requestNativeUnverifiedAddWallet(options);
      const launch = reserved ? readNativeWalletLaunch(window.sessionStorage) : null;
      const next = launch?.owner === draft.owner && launch.mode === "add"
        ? setDirectDepositLaunchSlot(browserDirectDepositStorage(), draft, launch.slotId) : null;
      if (next && options?.currentScope() && directIntentRef.current?.id === draft.id
        && directDepositOpenRef.current) { rememberDirectIntent(next); window.location.reload(); return; }
      if (directIntentRef.current?.id === draft.id) clearDirectIntent();
    } catch {
      if (directIntentRef.current?.id === draft.id) clearDirectIntent();
    } finally { nativeWalletNavigation.current = false; }
  }

  function claimDirectContinuation(grant: DirectDepositContinuation, amount: string, address: string): boolean {
    if (directContinuationRef.current !== grant || !confirmedDirectOwner || !getAuthAuthorizationHeader()
      || grant.revision !== getAuthSessionRevision() || grant.intent.owner !== confirmedDirectOwner
      || !directDepositOpenRef.current || document.visibilityState !== "visible"
      || currentWalletAction.current.route.startsWith("/admin")
      || !sameTonAddress(grant.address, address) || !sameTonAddress(currentWalletAction.current.address, address)) return false;
    directContinuationRef.current = null;
    setDirectContinuation(null);
    const claimed = claimDirectDepositIntent(browserDirectDepositStorage(), grant.intent,
      confirmedDirectOwner, window.location.hostname, amount);
    if (claimed) rememberDirectIntent(null);
    return claimed;
  }

  // Explicit Add survives the deliberate document boundary as a one-shot
  // connection chooser intent. It never sends a transaction.
  useEffect(() => {
    const launch = nativeBoot.ready?.launch;
    const direct = directIntentRef.current;
    const directLaunch = Boolean(direct && direct.owner === confirmedDirectOwner && directDepositOpenRef.current
      && !router.pathname.startsWith("/admin") && direct.challenge === null && launch?.owner === direct.owner
      && launch.slotId === direct.slotId);
    if (!launch || launch.mode !== "add" || nativeAddStarted.current
      || (router.pathname !== "/web-profile" && !directLaunch) || !restoreSettled || walletSession
      || !bindingTruthKnown || providerModalOpened || !nativeBoot.ready?.stillCurrent()) return;
    nativeAddStarted.current = true;
    try { writeNativeWalletLaunch(window.sessionStorage, { ...launch, mode: "pending" }); }
    catch { return; }
    if (directLaunch) void openWalletConnect("binding", false, false, direct);
    else void openWalletConnect("binding", false, true);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nativeBoot.ready, router.pathname, restoreSettled, walletSession, bindingTruthKnown, providerModalOpened, directIntent, depositOpen, confirmedDirectOwner]);

  function openHeaderWallet() {
    const request = ++walletLookup.current;
    if (!globalId || walletSession || walletsMe.isFetching || walletsMe.isError) {
      openProfile("wallet");
      return;
    }
    // With no live session, the header needs bindings only on an explicit click.
    const revision = getAuthSessionRevision();
    const current = () => request === walletLookup.current && revision === getAuthSessionRevision();
    return qc.fetchQuery(profileWalletOptions(globalId)).then(data => {
      if (!current()) return;
      if (data.wallets.some(wallet => wallet.is_active && wallet.proof_verified === true)) {
        openProfile("wallet");
      } else {
        void openWalletConnect();
      }
    }, () => {
      if (current()) openProfile("wallet");
    });
  }

  async function disconnectWalletSession() {
    try {
      await disconnectWallet();
    } catch {
      setConnectionPhase("error");
      setWalletHint(t("wallet.connection_failed"));
      toast(t("wallet.connection_failed"), "error");
      return;
    }
    // Do not carry a previous one-time TON Proof into the next connect.
    clearPendingTonProof(browserTonProofStorage());
    bindingAttemptRef.current = "";
    setProofState(null);
    setWalletModalOpened(false);
    if (globalId) {
      qc.invalidateQueries({
        queryKey: queryKeys.profile.wallets(globalId),
      }).catch(() => undefined);
    }
    setProofAccepted(false);
    setConnectionPhase("disconnected");
    setWalletHint(t("wallet.session_disconnected"));
    toast(t("wallet.session_disconnected"), "info");
  }

  function openDeposit() {
    directDepositOpenRef.current = true;
    setDepositOpen(true);
  }

  return (
    <LayoutContext.Provider
      value={{
        lang: props.lang,
        t,
        td,
        isVip: props.isVip,
        isAdmin: props.isAdmin,
        canRenderAdminPage,
        adminHeaderNavigation,
        appMode,
        settings: props.settings,
        setLang: props.setLang,
        setSettings: props.setSettings,
        confirm,
        toast,
        openProfile,
        openDeposit,
        openWalletConnect: (mode) => {
          // A generic connect action is not permission to replace a verified live transport.
          if (mode === undefined && restoreSettled && walletSession) {
            openProfile("wallet");
            return;
          }
          void openWalletConnect(mode);
        },
        selectNativeWalletSession,
        retainedWalletAddresses,
        openAdminPayoutWallet,
        openWalletLogin: () => { void openWalletLogin(); },
        disconnectWalletSession: () => {
          void disconnectWalletSession();
        },
        walletConnectionPhase: connectionPhase,
        walletHint,
        walletSessionConnected: sessionConnected,
        walletSessionAddress: walletSession?.address ?? null,
        walletSessionRestoring: !restoreSettled,
        walletProofAccepted: proofAccepted,
        availableWallets,
        telegramAvatarUrl: props.telegramAvatarUrl || null,
        avatarUrl,
        avatarEnergyVariant,
      }}
    >
      <FrontendShellRoot
        data-tma-shell-polish="viewport-theme-backbutton-safe-area"
        data-public-shell-route={isAdminRoute ? "admin" : "public"}
        data-interface-app-mode={appMode}
        data-efhc-source-styles={appMode === "user" ? "true" : undefined}
        data-admin-header-projection={isAdminRoute ? "true" : undefined}
        data-admin-header-global-theme-id={isAdminRoute ? customization.globalThemeId : undefined}
        data-admin-header-color-theme-id={isAdminRoute ? customization.colorThemeId : undefined}
        data-admin-header-chroma-canon={isAdminRoute ? "theme-03-tonal" : undefined}
        data-interface-customization-mode={customization.mode}
        data-user-overlay-blocked={customization.mode !== "idle" || Boolean(confirmation || depositOpen || registrationProvider || walletModalOpened || accountLogin) ? "true" : undefined}
        data-global-theme-id={isAdminRoute ? undefined : customization.globalThemeId}
        data-color-theme-id={isAdminRoute ? undefined : customization.colorThemeId}
        data-theme-chroma-canon={isAdminRoute ? undefined : "theme-03-tonal"}
        data-theme-page-surface="true"
        data-theme-page-marker={themePage.marker}
        data-theme-page-route={router.pathname}
        data-theme-page-groups={themePage.groups.join(",")}
        data-public-color-system={
          isAdminRoute ? undefined : "soft-muted"
        }
        data-public-ui-polish={
          isAdminRoute ? undefined : "route-harmony"
        }
        className={
          "bg-[var(--tg-bg)] efhc-shell efhc-game-shell " +
          "efhc-independent-shell efhc-tma-shell"
        }
        onClickCapture={customization.blockNonCustomizationInteraction}
        onSubmitCapture={customization.blockNonCustomizationInteraction}
        style={{
          height: "var(--efhc-shell-viewport-height, var(--tg-viewport-height))",
          minHeight: 0,
          paddingBottom: 0,
        }}
      >
        <button
          type="button"
          className="efhc-skip-link"
          onContextMenu={(event) => event.preventDefault()}
          style={{ userSelect: "none", WebkitUserSelect: "none", WebkitTouchCallout: "none" } as React.CSSProperties}
          onClick={() => {
            const main = document.getElementById("efhc-main-content");
            if (!main) return;
            main.focus({ preventScroll: true });
            main.scrollIntoView({ block: "start", inline: "nearest" });
          }}
        >
          {t("onboarding.skip")}
        </button>
        <FrontendShellFrame className="efhc-independent-shell_frame">
        <GlobalHeader
          username={username}
          avatarUrl={avatarUrl}
          avatarEnergyVariant={avatarEnergyVariant}
          avatar={resolvedAvatar}
          level={level}
          isVip={props.snapshot?.profile?.is_vip || props.isVip}
          hasActiv={props.snapshot?.profile?.has_activ || false}
          mainBalance={props.snapshot?.profile?.main_balance || "0"}
          bonusBalance={props.snapshot?.profile?.bonus_balance || "0"}
          walletConnected={walletConnected}
          appMode={appMode}
          onAvatar={() => {
            onTap("tap");
            openProfile();
          }}
          onDeposit={() => openDeposit()}
          adminNavigation={adminHeaderNavigation}
          adminPayoutWalletEnabled={adminPayoutWalletAllowed && restoreSettled}
          onOpenAdminPayoutWallet={openHeaderAdminPayoutWallet}
          onOpenWallet={openHeaderWallet}
        />
        <NetworkStatus t={t} />


        {!isAdminRoute && <InterfaceIndicators
          pageGroup={router.pathname === "/panels/portfolio"
            ? undefined // Portfolio places its PT selector next to the tab controls.
            : router.pathname === "/web-profile" ? undefined // profile, wallet and history own separate selectors
            : themePage.groups.find(group => group !== "HS" && group !== "BN") as InterfaceVariantGroup | undefined}
        />}

        <FrontendShellMain
          id="efhc-main-content"
          tabIndex={-1}
          className="efhc-main efhc-game-shell_main"
          data-admin-module-root={isAdminRoute ? "true" : undefined}
          data-user-bottom-nav-boundary={
            isAdminRoute ? undefined : "shared-layout"
          }
          style={{
            marginBottom: isAdminRoute
              ? undefined
              : bottomNavViewportHeight === null
                ? "var(--efhc-user-bottom-nav-viewport-reserve)"
                : `${bottomNavViewportHeight}px`,
            paddingBottom: shellBottomPadding,
            scrollPaddingBottom: isAdminRoute
              ? undefined
              : "var(--efhc-user-bottom-nav-boundary)",
          }}
        >
          {isAdminRoute && !canRenderAdminPage ? (
            <section aria-label="Admin access required" data-admin-access="denied" style={{maxWidth:640,margin:"24px auto",padding:20}}>
              <h1>EFHC Admin</h1>
              <p>Доступ к административным страницам закрыт. Для входа необходима действующая серверная сессия с соответствующими правами.</p>
            </section>
          ) : props.children}
        </FrontendShellMain>
        </FrontendShellFrame>

        {!isAdminRoute && (
          <nav
            ref={bottomNavElementRef}
            data-regression-nav-canon="v888"
            className={
              "fixed bottom-0 left-0 right-0 z-30 " +
              "efhc-nav efhc-game-nav"
            }
            style={{ paddingBottom: "var(--efhc-safe-bottom)" }}
          >
            <div className="efhc-game-nav_inner">
              <div
                ref={navSurface.ref}
                {...navSurface.handlers}
                className={
                  "efhc-pill efhc-game-nav_grid"
                }
                data-bn={navSurface.variant}
                data-global-static-nav="true"
                data-nav-geometry="wide-rounded-six"
                data-nav-icon-system="rounded-outline-v2"
                data-nav-language-policy="english-fixed"
              >
                {bottom.map((item, index) => {
                  const active = item.href === "/"
                    ? router.pathname === "/"
                    : router.pathname === item.href || router.pathname.startsWith(`${item.href}/`);
                  return (
                    <NavItem
                      key={item.key}
                      href={item.href}
                      active={active}
                      visualLabel={item.visualLabel}
                      navKey={item.key}
                      slot={index + 1}
                      icon={<AppNavIcon kind={item.kind} active={active} />}
                      onNav={() => onTap("nav")}
                    />
                  );
                })}
              </div>
            </div>
          </nav>
        )}

        {!isAdminRoute && <div
          className="efhc-customization-control-dock"
          data-regression-dock-canon="v888"
          data-has-bottom-nav={!isAdminRoute ? "true" : "false"}
          style={{
            bottom: !isAdminRoute && bottomNavViewportHeight !== null
              ? `${bottomNavViewportHeight + 9}px`
              : undefined,
          }}
          data-user-floating-boundary={
            isAdminRoute ? undefined : "shared-shell"
          }
        >
          <GlobalThemeControl />
          <InterfaceCustomizationButton hasBottomNav={true} />
        </div>}

        {toasts.length ? (
          <div className={isAdminRoute
            ? "fixed left-0 right-0 bottom-24 z-40 pointer-events-none"
            : "efhc-user-toast-stack"}>
            <div className={isAdminRoute ? "max-w-xl mx-auto px-4 grid gap-2" : "efhc-user-toast-list"}>
              {toasts.map((item) => (
                <div
                  key={item.id}
                  role={item.kind === "error" ? "alert" : "status"}
                  aria-live={item.kind === "error" ? "assertive" : "polite"}
                  aria-atomic="true"
                  data-admin-layout-toast={isAdminRoute ? item.kind : undefined}
                  data-toast-kind={isAdminRoute ? undefined : item.kind}
                  data-toast-frame={isAdminRoute ? undefined : item.frame}
                  className={isAdminRoute
                    ? "pointer-events-none rounded-2xl px-4 py-3 text-sm backdrop-blur bg-[var(--tg-secondary-bg)] text-[var(--tg-text)] border border-[color:var(--tg-hint)]"
                    : "efhc-user-toast"}
                >
                  {isAdminRoute ? item.msg : (
                    <>
                      <span className="efhc-user-toast-icon" aria-hidden="true">
                        {item.kind === "success" ? "✓" : item.kind === "error" ? "•" : "i"}
                      </span>
                      <span className="efhc-user-toast-message">{item.msg}</span>
                      <button
                        type="button"
                        className="efhc-user-toast-close"
                        aria-label={t("common.close")}
                        onClick={() => setToasts((prev) => prev.filter((entry) => entry.id !== item.id))}
                      >×</button>
                    </>
                  )}
                </div>
              ))}
            </div>
          </div>
        ) : null}

        <Modal
          open={registrationProvider !== null}
          onClose={() => { setRegistrationProvider(null); setRegistrationName(""); }}
          closeDisabled={registrationPending}
          title={t("profile.username_label")}
          portalColorThemeId={customization.colorThemeId}
          referenceLayout="settings"
        >
          <div className="efhc-profile-avatar-settings-group">
            <input aria-label={t("profile.username_label")} data-modal-initial-focus
              className="efhc-profile-avatar-url-input" type="text" autoComplete="nickname"
              maxLength={64} value={registrationName} disabled={registrationPending}
              onChange={(event) => { setRegistrationName(event.target.value); setRegistrationError(false); }} />
            <div className="efhc-profile-avatar-url-actions">
              <button type="button" disabled={!registrationName.trim() || registrationPending}
                onClick={() => void submitRegistrationName()}>{t("common.save")}</button>
            </div>
            {registrationError ? <div role="status" data-notification>{t("common.error")}</div> : null}
          </div>
        </Modal>

        <Modal open={adminHeaderNavigation && adminPayoutWalletAllowed && adminWalletDialogOpen}
          onClose={() => setAdminWalletDialogOpen(false)} title="Кошелёк выплат">
          <div data-admin-primitive="modal" data-admin-payout-wallet-dialog="true" className="grid gap-3">
            {activeAdapterId === "tonconnect" && walletSession ? (
              <>
                <p className="text-sm break-all">{publicRecipientAddress(walletSession.address) || "—"}</p>
                <button type="button" className="efhc-btn-secondary"
                  onClick={() => void connectHeaderPayoutWallet(true)}>Сменить кошелёк</button>
              </>
            ) : <button type="button" className="efhc-btn-secondary"
              onClick={() => void connectHeaderPayoutWallet()}>Подключить кошелёк</button>}
            {adminWalletError ? <p role="alert" data-admin-feedback="error">{adminWalletError}</p> : null}
          </div>
        </Modal>

        <ConfirmationDialog
          request={confirmation}
          appearance={isAdminRoute ? undefined : router.pathname === "/exchange" ? "user-exchange"
            : router.pathname === "/panels" ? "user-panels" : "user"}
          colorThemeId={customization.colorThemeId}
          cancelLabel={t("common.cancel")}
          onDecision={settleConfirmation}
        />

        <DepositModal
          open={depositOpen}
          onClose={() => { directDepositOpenRef.current = false; clearDirectIntent(); setDepositOpen(false); }}
          walletConnectionPhase={connectionPhase}
          restoreIntent={directIntent}
          continuation={directContinuation}
          onCancelIntent={clearDirectIntent}
          claimContinuation={claimDirectContinuation}
          onRequestWallet={openDirectDepositWallet}
        />
      </FrontendShellRoot>
    </LayoutContext.Provider>
  );
}
