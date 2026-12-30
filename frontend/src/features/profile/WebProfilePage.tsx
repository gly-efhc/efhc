import React, {
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { useRouter } from "next/router";
import { useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "../../queries/queryKeys";
import { subscribeShopBalanceSignal } from "../../lib/shopBalanceSignal";

import { useInterfaceVariantSurface } from "../../hooks/useInterfaceVariantSurface";
import { Button } from "../../components/ui/Button";
import { LayoutContext } from "../../components/Layout";
import { Modal } from "../../components/ui/Modal";
import { AvatarPreferenceEditor } from "../../components/profile/AvatarPreferenceEditor";
import {useTutorialNamePreview,useTutorialVisualPreview} from "../tutorial/presentation-bridge";
import { ProfileUsernameEditor } from "../../components/profile/ProfileUsernameEditor";
import { InterfaceCustomizationContext } from "../../components/interface-settings/InterfaceCustomizationProvider";
import { ProfileSettingsDialog } from "../../components/profile/ProfileSettingsDialog";
import { AccountProviders } from "./AccountProviders";
import styles from "./profile-navigation.module.css";
import type { Lang } from "../../lib/i18n";
import type { PortugueseLocale } from "../../hooks/usePortugueseLocale";
import { useNotificationPreferences } from "../../hooks/useNotificationPreferences";
import { getUserLevel } from "../../lib/skins";
import { formatD8ToHuman, sumScaledDown } from "../../lib/format";
import { publicApiErrorMessage } from "../../lib/publicError";
import { type ProfileHistoryItem } from "../../services/profile.service";
import type { UserSettings } from "../../lib/settings";
import type { PanelsSummary } from "../../types/panels";
import { useProfileWallets } from "../../queries/useProfile";
import { useAuthOwnerGlobalId, useAuthSessionController } from "../../auth/AuthSessionProvider";
import { isDemoGuestSession } from "../../demo/session";
import {
  useProfileHistoryExport,
  useProfileWalletActions,
  useUnifiedProfileHistory,
} from "../../queries/useProfile";
import { ProfileWalletSection } from
  "../../components/profile/ProfileWalletSection";
import { ProfileHistorySection, type HistoryFilter } from
  "../../components/profile/ProfileHistorySection";
import { ProfileAvatarVisual } from
  "../../components/profile/ProfileAvatarVisual";
import { CompactLanguagePicker } from
  "../../components/profile/CompactLanguagePicker";
import {
  balanceHistoryReasonLabel,
} from "../../lib/humanLabels";
import { navigateBackWithinApp, navigateHomeWithinApp } from
  "../../lib/appBackNavigation";

const SETTINGS_GEAR_INNER_PATH =
  "M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Z";

const SETTINGS_GEAR_OUTER_PATH = [
  "M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06",
  "a2 2 0 1 1-2.83 2.83l-.06-.06A1.65 1.65 0 0 0 15 19.4",
  "a1.65 1.65 0 0 0-1 .6V20a2 2 0 1 1-4 0v-.09",
  "a1.65 1.65 0 0 0-1-.6 1.65 1.65 0 0 0-1.82.33",
  "l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.6 15",
  "a1.65 1.65 0 0 0-.6-1H4a2 2 0 1 1 0-4h.09",
  "a1.65 1.65 0 0 0 .6-1 1.65 1.65 0 0 0-.33-1.82",
  "l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.6",
  "h.01a1.65 1.65 0 0 0 1-.6V4a2 2 0 1 1 4 0v.09",
  "a1.65 1.65 0 0 0 1 .6 1.65 1.65 0 0 0 1.82-.33",
  "l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9",
  "v.01a1.65 1.65 0 0 0 .6 1H20a2 2 0 1 1 0 4h-.09",
  "a1.65 1.65 0 0 0-.51 1Z",
].join("");

type ProfileSnap = {
  active_payment?: {
    flow_truth?: {
      product_state?: string | null;
      canonical_center?: string | null;
    } | null;
  } | null;
  latest_withdraw_status?: string | null;
  latest_withdraw_outcome?: {
    outcome_kind?: string | null;
  } | null;
  profile?: {
    username?: string | null;
    is_vip?: boolean;
    has_activ?: boolean;
    main_balance?: string;
    bonus_balance?: string;
    total_generated_kwh?: string;
    available_kwh?: string;
    exchanged_kwh_total?: string;
  };
  panels?: PanelsSummary | null;
};



type Props = {
  snap: ProfileSnap | null;
  settings: UserSettings;
  setSettings: (settings: UserSettings) => void;
};

type Tab = "profile" | "wallet" | "history" | "faq" | "providers";

function readAmount(value: string | undefined): string {
  return formatD8ToHuman(value || "0");
}



function addD8ToHuman(
  a: string | undefined,
  b: string | undefined,
): string {
  try {
    return formatD8ToHuman(sumScaledDown(a || "0", b || "0", 8));
  } catch {
    return "0";
  }
}


// History reason i18n compatibility anchors:
// history.reason.exchange_kwh
// history.reason.panel_purchase
// history.reason.admin_credit
// history.reason.admin_debit
// history.reason.withdraw
// history.reason.shop_purchase
// history.reason.unknown
function reasonLabel(
  reason: string,
  t: (key: string) => string,
): string {
  return balanceHistoryReasonLabel(reason, t);
}

function goHome(router: ReturnType<typeof useRouter>) {
  void navigateHomeWithinApp(router);
}

function goBack(router: ReturnType<typeof useRouter>) {
  navigateBackWithinApp(router);
}




function TabButton(props: {
  active: boolean;
  label: string;
  trustSurface: Tab;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className={
        "efhc-profile-tab " + styles.primaryTab + " " +
        (props.active ? "efhc-profile-tab--active" : "")
      }
      data-profile-tab={props.trustSurface}
      data-active={props.active ? "true" : "false"}
      aria-selected={props.active}
      data-profile-trust-tab={props.trustSurface}
      onClick={props.onClick}
    >
      {props.label}
    </button>
  );
}

export default function WebProfilePage(props: Props) {
  const globalId = useAuthOwnerGlobalId();
  const queryClient = useQueryClient();
  const notifications = useNotificationPreferences();
  const tutorialNamePreview=useTutorialNamePreview();
  const tutorialVisualPreview=useTutorialVisualPreview();
  const auth = useAuthSessionController();
  const router = useRouter();
  const ctx = useContext(LayoutContext);
  const { colorThemeId } = useContext(InterfaceCustomizationContext);
  const t = ctx.t;
  const hasSignedAccount = auth.status === "authenticated" && Boolean(auth.context)
    && !isDemoGuestSession() && !/guest|visual/i.test(auth.context?.provider || "");
  const walletActions = useProfileWalletActions();
  const [historyFilter, setHistoryFilter] = useState<HistoryFilter>("all");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [avatarEditorOpen, setAvatarEditorOpen] = useState(false);
  const [usernameEditorOpen, setUsernameEditorOpen] = useState(false);
  useEffect(() => { setUsernameEditorOpen(false); }, [globalId]);
  const historyExport = useProfileHistoryExport((nextFreeAt) => ctx.confirm(
    "journal-export", t("history.export_payment_title"),
    t("history.export_payment_detail").replace("{date}", new Date(nextFreeAt).toLocaleString(ctx.lang)),
    t("history.export_pay"),
  ));
  const historyExporting = historyExport.isPending;
  const section = String(router.query.section || "profile");
  const activeTab: Tab =
    section === "wallet" || section === "history" ||
    section === "providers"
      ? section as Tab
      : "profile";
  const walletsQ = useProfileWallets(activeTab === "wallet" || activeTab === "providers");
  const isBalanceTab = activeTab === "history";
  const profileSurface = useInterfaceVariantSurface<HTMLDivElement>("PM", {
    dotsPlacement: "below",
    registerDots: activeTab === "profile" || activeTab === "providers",
    interactive: activeTab === "profile" || activeTab === "providers",
  });

  useEffect(() => {
    if (section === "faq") {
      void router.replace("/faq");
    }
  }, [router, section]);

  const unifiedHistoryQ = useUnifiedProfileHistory(
    activeTab === "history",
  );

  // One confirmed Shop event refreshes only this active signed Balance view.
  // Hidden/closed/isolated contexts rely on existing entry freshness instead.
  useEffect(() => {
    if (!hasSignedAccount || !globalId || !isBalanceTab) return;
    return subscribeShopBalanceSignal(globalId, () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.account.current(globalId), exact: true, refetchType: "active" });
      void queryClient.invalidateQueries({ queryKey: queryKeys.profile.unifiedHistory(globalId), exact: true, refetchType: "active" });
    }, () => document.visibilityState === "visible" && navigator.onLine !== false);
  }, [globalId, hasSignedAccount, isBalanceTab, queryClient]);

  const profile = props.snap?.profile || {};
  const username = profile.username || t("profile.guest_user");
  const accountsEntryTitle = t(hasSignedAccount
    ? "profile.linked_accounts_action" : "profile.sign_in_action");
  const level = useMemo(
    () => getUserLevel(profile.total_generated_kwh || "0"),
    [profile.total_generated_kwh],
  );
  const total = readAmount(profile.total_generated_kwh);
  // The selected PM owns only Profile composition; the shared material and
  // all existing account actions stay on the established runtime.
  const profileTemplate = profileSurface.selection;
  const alternateProfile = activeTab === "profile" && /^PM-0[236789]$/.test(profileTemplate);
  const inlineGeneration = alternateProfile && ["PM-06", "PM-08"].includes(profileTemplate);
  const headlineGeneration = alternateProfile && profileTemplate === "PM-07";
  const generationText = `${total} kWh`;
  const generationStat = (
    <div className="source-stat efhc-profile-generation" data-profile-generation="true">
      <div className="source-stat-label">{t("profile.total_generated")}</div>
      <div className="source-stat-value" data-profile-generation-value="true"
        style={{ "--efhc-profile-generation-fit": `${100 / (generationText.length * .74)}cqi` } as React.CSSProperties}>{generationText}</div>
    </div>
  );
  const main = readAmount(profile.main_balance);
  const bonus = readAmount(profile.bonus_balance);
  const totalBalance = addD8ToHuman(
    profile.main_balance,
    profile.bonus_balance,
  );
  const isVip = Boolean(ctx.isVip || profile.is_vip);
  const isActive = Boolean(profile.has_activ);
  const wallets = walletsQ.data?.wallets || [];
  const historyItems = useMemo<ProfileHistoryItem[]>(
    () => unifiedHistoryQ.data?.pages.flatMap((page) => page.items) || [],
    [unifiedHistoryQ.data],
  );
  const walletsError = walletsQ.error
    ? publicApiErrorMessage(walletsQ.error, t, "profile.error_wallet")
    : null;
  const setTab = (tab: Tab) => {
    const query = tab === "profile" ? undefined : { section: tab };
    void router.replace(
      { pathname: "/web-profile", query },
      undefined,
      { shallow: true },
    );
  };

  const updateLang = (lang: Lang, portugueseLocale?: PortugueseLocale) => {
    ctx.setLang(lang, portugueseLocale);
  };

  // Единый history stream сохраняет уже загруженные данные во время refetch.
  const historyLoading =
    unifiedHistoryQ.isFetching;
  const historyCursor = unifiedHistoryQ.hasNextPage
    ? unifiedHistoryQ.data?.pages.at(-1)?.next_cursor || null
    : null;
  const historyError = unifiedHistoryQ.error
    ? publicApiErrorMessage(
      unifiedHistoryQ.error,
      t,
      "profile.error_history",
    )
    : null;

  const refreshHistory = () => {
    void unifiedHistoryQ.refetch();
  };

  const loadMoreHistory = () => {
    if (
      unifiedHistoryQ.hasNextPage
      && !unifiedHistoryQ.isFetchingNextPage
    ) {
      void unifiedHistoryQ.fetchNextPage();
    }
  };

  const exportSelectedBalanceHistory = async (format: "csv" | "xlsx") => {
    if (historyExporting) return;
    try {
      await historyExport.mutateAsync({ format, category: historyFilter });
    } catch (error) {
      ctx.toast(publicApiErrorMessage(error, t, "history.export_error"), "error");
    }
  };

  return (
    <div
      className="efhc-profile-page source-profile-page efhc-profile-modal-theme"
      id="profilePage"
      ref={profileSurface.ref}
      data-wg="WG-01"
      data-pm={profileSurface.variant}
      data-profile-template={profileTemplate}
      {...profileSurface.handlers}
      data-public-visual-trust="profile-wallet-history-faq"
      data-profile-active-tab={activeTab}
      data-public-surface="web-profile"
      data-public-no-admin-diagnostics="true"
      data-public-no-raw-payload="true"
    >
      <div className="efhc-profile-topbar source-profile-topbar">
        <button type="button" className="source-button secondary" data-app-navigation="back" onClick={() => activeTab === "providers" ? setTab("profile") : goBack(router)}>
          ← {t("profile.back")}
        </button>
        <strong>{t("profile.page_title")}</strong>
        <div className="efhc-profile-topbar_actions source-row">
          {ctx.canRenderAdminPage || ctx.isAdmin ? (
            <button
              type="button"
              className="source-button secondary"
              onClick={() => void router.push("/admin")}
            >
              {t("nav.admin")}
            </button>
          ) : null}

          <button type="button" className="source-button secondary" data-app-navigation="exit-profile" onClick={() => goHome(router)}>
            {t("profile.exit")}
          </button>
        </div>
      </div>

      <section
        className="efhc-profile-hero source-profile-hero"
        data-profile-hero-layout="three-line"
        data-profile-hero-size="vertical-fit"
      >
        <button
          type="button"
          className="efhc-profile-avatar efhc-profile-avatar-button source-profile-avatar"
          onClick={() => setAvatarEditorOpen(true)}
          aria-label={t("profile.edit_profile_photo")}
          title={t("profile.edit_profile_photo")}
          data-profile-avatar-entry="settings"
        >
          <ProfileAvatarVisual
            settings={props.settings}
            telegramAvatarUrl={ctx.telegramAvatarUrl}
            size={26}
            fillPhoto
            alt={username}
          />
        </button>
        <span className="sr-only" data-i18n-v125-runtime="profile-avatar-source-note">
          {t("profile.avatar_source_note")}
        </span>
        <div className="efhc-profile-identity source-profile-identity">
          <div className="efhc-profile-name-row">
            <div className="efhc-profile-name source-profile-name">{tutorialNamePreview ? (
              <div className="efhc-profile-inline-username" data-tutorial-username-preview="true">
                <input className="efhc-profile-avatar-url-input" type="text" aria-label={t("profile.username_label")} value={username} disabled readOnly />
              </div>
            ) : hasSignedAccount ? (
              usernameEditorOpen ? (
                <ProfileUsernameEditor key={globalId} initialName={username} confirmWithCheck
                  onConfirmed={() => setUsernameEditorOpen(false)} onCancel={() => setUsernameEditorOpen(false)} />
              ) : (
                <button type="button" className="efhc-profile-username-trigger" data-profile-username-edit-trigger="true"
                  onClick={() => setUsernameEditorOpen(true)}>{username}</button>
              )
            ) : username}</div>

          </div>
          <div
            className="efhc-profile-global-id standalone-profile-global-id"
            data-profile-global-id={globalId || "unavailable"}
          >
            <span><span data-tutorial-global-id-label="true" data-tutorial-visual-preview={tutorialVisualPreview==="globalId"?"true":undefined} style={tutorialVisualPreview==="globalId"?{color:"var(--efhc-ct-accent)",fontWeight:700}:undefined}>Global ID</span> -</span>
            <strong>{globalId || "—"}</strong>
          </div>
          <div
            className="efhc-profile-third-row source-profile-third-row"
            data-profile-status-model="equal-lvl-vip-activ"
          >
            <span className="efhc-profile-status efhc-profile-status--level">
              <span data-i18n-fixed-token="Lvl">Lvl</span> {level}
            </span>
            <span
              className={
                "efhc-profile-status " +
                (isVip
                  ? "efhc-profile-status--on"
                  : "efhc-profile-status--off")
              }
              data-profile-vip-status={isVip ? "active" : "inactive"}
            >
              {t("profile.vip_badge")}
            </span>
            <span
              className={
                "efhc-profile-status " +
                (isActive
                  ? "efhc-profile-status--on"
                  : "efhc-profile-status--off")
              }
              data-profile-active-status={
                isActive ? "active" : "inactive"
              }
            >
              {t("profile.active_badge")}
            </span>
          </div>
        </div>
        {inlineGeneration ? generationStat : null}
      </section>

      {headlineGeneration ? (
        <div className="source-stats two efhc-profile-generation-strip" data-profile-main-data="1303">
          {generationStat}
        </div>
      ) : null}

      <div
        className={`efhc-profile-tabs ${styles.primaryTabs}`}
        data-profile-primary-navigation="profile-wallet-history-faq"
      >
        <TabButton
          active={activeTab === "profile" || activeTab === "providers"}
          label={t("profile.section_profile_tab")}
          trustSurface="profile"
          onClick={() => setTab("profile")}
        />
        <TabButton
          active={activeTab === "wallet"}
          label={t("wallet.title")}
          trustSurface="wallet"
          onClick={() => setTab("wallet")}
        />
        <TabButton
          active={activeTab === "history"}
          label={t("profile.section_history_tab")}
          trustSurface="history"
          onClick={() => setTab("history")}
        />
        <TabButton
          active={false}
          label={t("faq.title")}
          trustSurface="faq"
          onClick={() => void router.push("/faq")}
        />
      </div>

      {activeTab === "providers" ? (
        <section
          className="grid gap-3 efhc-profile-provider-page"
          data-profile-content="providers"
          data-provider-route="account-providers"
        >
          <AccountProviders
            hasVerifiedWallet={wallets.some((wallet) => wallet.is_active && wallet.proof_verified === true)}
            walletStatusPending={walletsQ.isFetching || (!walletsQ.data && !walletsQ.isError)}
            walletStatusUnavailable={Boolean(walletsError)}
            walletActionPending={ctx.walletSessionRestoring
              || ctx.walletConnectionPhase === "restoring" || ctx.walletConnectionPhase === "connecting" || ctx.walletConnectionPhase === "verifying"}
            onOpenWallet={() => setTab("wallet")}
            onLoginWallet={ctx.openWalletLogin}
            onConnectWallet={() => {
              ctx.openWalletConnect("binding");
              setTab("wallet");
            }}
          />
        </section>
      ) : null}

      {activeTab === "wallet" ? (
        <section
          className="grid gap-3"
          data-wallet-list-boundary="wallet-list-only-1305"
          data-wallet-error-microcopy="safe-1306"
          data-profile-content="wallet"
        >
            <ProfileWalletSection
              wallets={wallets}
              walletsLoading={walletsQ.isFetching || (Boolean(globalId) && !walletsQ.data && !walletsQ.isError)}
              walletsError={walletsError}
              walletHint={ctx.walletHint}
              sessionConnected={ctx.walletSessionConnected}
              sessionWalletAddress={ctx.walletSessionAddress}
              sessionRestoring={ctx.walletSessionRestoring}
              tonProofAccepted={ctx.walletProofAccepted}
              connectionPhase={ctx.walletConnectionPhase}
              availableWallets={ctx.availableWallets}
              onConnect={ctx.openWalletConnect}
              retainedWalletAddresses={ctx.retainedWalletAddresses}
              onSelectSession={ctx.selectNativeWalletSession}
              onDisconnectSession={ctx.disconnectWalletSession}
              onMakePrimary={(id) => {
                void walletActions.mutateAsync({
                  kind: "make-primary",
                  walletId: id,
                }).catch(() => {
                  ctx.toast(t("common.action_not_available_now"), "error");
                });
              }}
              onRemove={(id) => {
                void walletActions.mutateAsync({
                  kind: "remove",
                  walletId: id,
                }).catch(() => {
                  ctx.toast(t("common.action_not_available_now"), "error");
                });
              }}
              hapticsEnabled={props.settings.haptics_enabled}
            />
        </section>
      ) : null}

      {activeTab === "history" ? (
        <section className="grid gap-3" data-profile-content="history">
            <ProfileHistorySection
              appearance="balance-page"
              totalBalance={totalBalance}
              mainBalance={main}
              bonusBalance={bonus}
              items={historyItems}
              loading={historyLoading}
              error={historyError}
              nextCursor={historyCursor}
              activeFilter={historyFilter}
              onFilterChange={setHistoryFilter}
              onRefresh={refreshHistory}
              onLoadMore={loadMoreHistory}
              onExportCsv={() => void exportSelectedBalanceHistory("csv")}
              onExportXlsx={() => void exportSelectedBalanceHistory("xlsx")}
              withdrawHref="/withdraw"
              exporting={historyExporting}
              reasonLabel={(reason) => reasonLabel(reason, t)}
            />
        </section>
      ) : null}

      {activeTab === "profile" ? (
        <section className="grid gap-3" data-profile-content="profile">
          {!inlineGeneration && !headlineGeneration ? (
            <div className="source-stats two" data-profile-main-data="1303">
              {!alternateProfile ? (
                <div className="source-stat">
                  <div className="source-stat-label">{t("profile.username_label")}</div>
                  <div className="source-stat-value">{username}</div>
                </div>
              ) : null}
              {generationStat}
            </div>
          ) : null}
          <div className="source-card source-profile-settings-card efhc-profile-action-card">
            <div className="efhc-profile-card-heading source-row">
              <div className="min-w-0">
                <div className="source-card-title">
                  {t("profile.interface_title")}
                </div>
                <p className="source-muted">
                  {t("profile.interface_account_note")}
                </p>
              </div>
              <button
                type="button"
                className="efhc-profile-settings-button source-button secondary"
                aria-label={t("profile.settings_title")}
                title={t("profile.settings_title")}
                onClick={() => setSettingsOpen(true)}
                data-profile-settings-entry="interface-card" data-profile-settings-placement="interface-card"
              >
                <svg
                  aria-hidden="true"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d={SETTINGS_GEAR_INNER_PATH} />
                  <path d={SETTINGS_GEAR_OUTER_PATH} />
                </svg>
              </button>
            </div>
            <div className="source-profile-compact-controls">
              <div className="source-profile-compact-control">
              <CompactLanguagePicker
                profileSurface centerOnScreen
                value={props.settings.lang}
                label={t("profile.language")}
                showLabel={false}
                getLabel={(lang) => t(`profile.lang.${lang}`)}
                onChange={updateLang}
              />
              {notifications?.languageErrorKey ? <small role="status" data-user-feedback-kind="error">{t(notifications.languageErrorKey)}</small> : null}
              </div>
            </div>
          </div>
          <Button
            type="button"
            variant="secondary"
            className="w-full source-button wide secondary efhc-profile-provider-entry"
            data-provider-entry="profile-footer"
            data-account-authenticated={hasSignedAccount ? "true" : "false"}
            onClick={() => setTab("providers")}
          >
            {accountsEntryTitle}
          </Button>
        </section>
      ) : null}

      <ProfileSettingsDialog
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        settings={props.settings}
        setSettings={props.setSettings}
      />
      <Modal
        open={avatarEditorOpen}
        onClose={() => setAvatarEditorOpen(false)}
        title={t("profile.edit_profile_photo")}
        portalColorThemeId={colorThemeId}
      >
        <AvatarPreferenceEditor />
      </Modal>
    </div>
  );
}
