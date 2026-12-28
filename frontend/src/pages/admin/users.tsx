import { AdminThemedSelect } from "../../components/admin/AdminThemedSelect";
import { AdminRefreshButton } from "../../components/admin/AdminPage";
import React, { useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { useRouter } from "next/router";

import { LayoutContext } from "../../components/Layout";
import { useAuthSessionController } from "../../auth/AuthSessionProvider";
import { cachedAdminView, captureAdminSession, isAdminSessionCurrent, subscribeAdminView } from "../../lib/adminViewState";
import { adminRecentUsersKey, readRecentAdminUsers, rememberRecentAdminUser } from "../../lib/adminRecentUsers";
import { AdminListExpandControl, useAdminListWindow } from "../../components/admin/AdminListWindow";
import { AdminUserHistorySection, AdminBalanceSummaryRow } from "../../components/admin/AdminUserHistorySection";
import { fitAdminLabel } from "../../components/admin/fitAdminLabel";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { TelegramEmptyState } from "../../components/ui/telegram/TelegramEmptyState";
import { UnifiedAvatar } from "../../components/profile/UnifiedAvatar";
import { resolveDisplayAvatar } from "../../components/profile/RankAvatarVisual";
import { rankAvatarSchema, type RankAvatar } from "../../services/ranks.service";
import userTabsStyles from "../../styles/admin-user-tabs.module.css";
import { useT } from "../../hooks/useT";
import {
  formatD8ToHuman,
  format8,
  fromScaledBigint,
  sumScaledDown,
  toScaledBigintDown,
} from "../../lib/format";
import { newIdempotencyKey } from "../../lib/idempotency";
import { getUserLevel } from "../../lib/skins";
import { balanceHistoryReasonLabel } from "../../lib/humanLabels";
import { navigateBackWithinApp } from "../../lib/appBackNavigation";
import { parseGlobalId, type GlobalId } from "../../types/identity";
import {
  adminPath,
  ADMIN_USERS_GLOBAL_ID_HISTORY_PATH,
  ADMIN_USERS_GLOBAL_ID_PATH,
  ADMIN_USERS_GLOBAL_ID_PANELS_ACTIVATE_PATH,
  ADMIN_USERS_RESOLVE_PROVIDER_PATH,
  ADMIN_TRANSFER_PATH,
} from "../../lib/api/generated/adminSeams";
import { adminUiErrorMessage } from "../../lib/adminError";
import { useAdminPageGlobalIdSelection } from "../../hooks/admin/useAdminPageGlobalIdSelection";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import {
  profileHistoryPageSchema,
  type ProfileHistoryItem,
} from "../../services/profile.service";

type UserDetail = {
  global_id: GlobalId;
  username?: string | null;
  public_social_handles?: { provider: string; username: string }[];
  is_active: boolean;
  is_vip: boolean;
  ton_wallet?: string | null;
  main_balance: string;
  bonus_balance: string;
  available_kwh: string;
  total_generated_kwh: string;
  active_panels_count: number;
  last_seen_at?: string | null;
  created_at: string;
  updated_at: string;
  vip_checked_at?: string | null;
  vip_since?: string | null;
  last_sync_at?: string | null;
  avatar?: RankAvatar;
};

type Tab = "profile" | "funds" | "history" | "providers";
type TransferDirection = "credit" | "debit";
type TransferBalance = "main" | "bonus";

type TransferState = {
  direction: TransferDirection;
  balance: TransferBalance;
  amount: string;
  reason: string;
};

const ADMIN_USERS_LAST_GLOBAL_ID_KEY = "efhc:admin:users:last-global-id";
const PANEL_PRICE_EFHC = "100.00000000";

function normalAmount(value: string): string {
  return value.trim().replace(",", ".");
}

function userLabel(name?: string | null): string {
  return name?.trim().replace(/^@+/, "").trim() || "Пользователь";
}

const socialProviderLabels: Record<string, string> = { telegram: "Telegram", facebook: "Facebook", discord: "Discord", github: "GitHub" };

function normalizeTab(value: unknown): Tab {
  return value === "funds" || value === "history" || value === "providers"
    ? value
    : "profile";
}

function SectionCard(
  props: React.PropsWithChildren<{ title: string; note?: string; eam?: string }>,
) {
  return (
    <section className="efhc-card efhc-admin-user-section-card p-3.5 space-y-3" data-eam-family={props.eam}>
      <div className="space-y-1">
        <div className="efhc-admin-user-section-title">{props.title}</div>
        {props.note ? (
          <div className="text-xs text-[color:var(--tg-hint)]">{props.note}</div>
        ) : null}
      </div>
      {props.children}
    </section>
  );
}

export default function AdminUsersPage() {
  const auth = useAuthSessionController();
  const adminOwner = auth.status === "authenticated" ? auth.context?.global_id ?? null : null;
  // Remount all selection state when the authenticated account changes. The
  // navigation history must never restore another administrator’s selection.
  return <AdminUsersContent key={adminOwner ?? "unbound"} adminOwner={adminOwner} />;
}

function AdminUsersContent({ adminOwner }: { adminOwner: GlobalId | null }) {
  const router = useRouter();
  const ctx = useContext(LayoutContext);
  const adminApiRequest = useAdminLinkedTransport();
  const t = useT();
  const access = useSyncExternalStore(subscribeAdminView, () => cachedAdminView(adminOwner), () => null);
  const recentOwner = access === "allowed" ? adminOwner : null;
  const { selectedGlobalId, restored: selectionRestored, rememberGlobalId, clearGlobalId } = useAdminPageGlobalIdSelection("users", { storageKey: `${ADMIN_USERS_LAST_GLOBAL_ID_KEY}:${adminOwner ?? "unbound"}` });
  const [globalIdInput, setGlobalIdInput] = useState("");
  const [selected, setSelected] = useState<UserDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [uiError, setUiError] = useState("");
  const [busyAction, setBusyAction] = useState("");
  const [providerSubject, setProviderSubject] = useState("");
  const [providerLoading, setProviderLoading] = useState(false);
  const [recentIds, setRecentIds] = useState<GlobalId[]>([]);
  const recentGlobalIds = recentOwner ? recentIds : [];
  const [notice, setNotice] = useState("");
  const [transferConfirmed, setTransferConfirmed] = useState(false);
  const [transferIdempotencyKey, setTransferIdempotencyKey] = useState("");
  const [panelConfirmed, setPanelConfirmed] = useState(false);
  const [panelIdempotencyKey, setPanelIdempotencyKey] = useState("");
  const [historyItems, setHistoryItems] = useState<ProfileHistoryItem[]>([]);
  const [historyCursor, setHistoryCursor] = useState<string | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const historyWindow = useAdminListWindow(historyItems, `admin-user-history:${selected?.global_id || "none"}`);
  const [historyFilter, setHistoryFilter] = useState("all");
  const [historySelectionRevision, setHistorySelectionRevision] = useState(0);
  const userRequestGeneration = useRef(0);
  const userSelectionPending = useRef(false);
  const confirmedOwner = useRef<GlobalId | null>(null);
  const requestedOwner = useRef<string | null>(null);
  const inputOwner = useRef("");
  const actionInFlight = useRef(false);
  const historyRequestGeneration = useRef(0);
  const historyFirstResponse = useRef<{ owner: GlobalId; raw: unknown } | null>(null);
  // Cycle0238: any future Balance/History export must use the exact-one-user
  // guard in lib/adminUsersBalanceHistoryExportGuard.ts before download.
  const [transfer, setTransfer] = useState<TransferState>({
    direction: "credit",
    balance: "bonus",
    amount: "100.00000000",
    reason: "Перевод средств",
  });

  const activeTab = normalizeTab(router.query.section);
  const globalId = globalIdInput.trim();
  const validGlobalId = /^\d{10}$/.test(globalId);

  const rememberUser = (id: GlobalId, session: ReturnType<typeof captureAdminSession>) => {
    // Record only a matching server-confirmed lookup in the original live
    // Admin session. Offline detail snapshots must not add a recent entry.
    if (!adminOwner || cachedAdminView(adminOwner) !== "allowed" || !isAdminSessionCurrent(session)) return;
    rememberGlobalId(id);
    setRecentIds(rememberRecentAdminUser(adminOwner, id, recentGlobalIds));
  };

  function selectRecentUser(id: GlobalId) {
    if (!recentOwner || cachedAdminView(recentOwner) !== "allowed") return;
    // A saved ID is navigation metadata only, not cached details or access.
    void loadUser(id, activeTab, "live");
  }

  const showNotice = (message: string) => {
    setNotice(message);
  };

  const setTab = (tab: Tab) => {
    if (userSelectionPending.current) return;
    const query: Record<string, string> = {};
    if (selected?.global_id) query.global_id = String(selected.global_id);
    if (tab !== "profile") query.section = tab;
    void router.replace(
      { pathname: "/admin/users", query },
      undefined,
      { shallow: true, scroll: false },
    );
  };

  function beginUserSelection() {
    const generation = ++userRequestGeneration.current;
    userSelectionPending.current = true;
    ++historyRequestGeneration.current;
    historyFirstResponse.current = null;
    setHistoryItems([]);
    setHistoryCursor(null);
    setHistoryLoading(false);
    setHistoryError(null);
    setTransferConfirmed(false);
    setTransferIdempotencyKey("");
    setPanelConfirmed(false);
    setPanelIdempotencyKey("");
    return generation;
  }

  async function loadUser(id: string, nextTab: Tab = activeTab, readMode: "fresh" | "live" = "live") {
    if (!/^\d{10}$/.test(id)) {
      setUiError("Global ID должен содержать ровно 10 цифр.");
      return;
    }
    const session = captureAdminSession();
    const generation = beginUserSelection();
    requestedOwner.current = id;
    inputOwner.current = id;
    setGlobalIdInput(id);
    if (confirmedOwner.current !== id) {
      confirmedOwner.current = null;
      setSelected(null);
    }
    setProviderLoading(false);
    setLoading(true);
    setUiError("");
    try {
      const requestedId = parseGlobalId(id);
      const data = await adminApiRequest<UserDetail>(
        adminPath(ADMIN_USERS_GLOBAL_ID_PATH, { global_id: requestedId }),
        "GET", {}, readMode,
      );
      if (generation !== userRequestGeneration.current) return;
      if (data.global_id !== requestedId) throw new Error("Unexpected Global ID in user response");
      confirmedOwner.current = requestedId;
      inputOwner.current = String(requestedId);
      const avatar = rankAvatarSchema.safeParse(data.avatar);
      setSelected({ ...data, avatar: avatar.success ? avatar.data : undefined });
      setGlobalIdInput(String(data.global_id));
      if (readMode === "live") rememberUser(data.global_id, session);
      setTransferConfirmed(false);
      setTransferIdempotencyKey("");
      setPanelConfirmed(false);
      setPanelIdempotencyKey("");
      setHistoryItems([]);
      setHistoryCursor(null);
      historyRequestGeneration.current++;
      historyFirstResponse.current = null;
      setHistoryLoading(false);
      setHistorySelectionRevision(value => value + 1);
      setHistoryError(null);

      const query: Record<string, string> = {
        global_id: String(data.global_id),
      };
      if (nextTab !== "profile") query.section = nextTab;
      void router.replace(
        { pathname: "/admin/users", query },
        undefined,
        { shallow: true, scroll: false },
      );
    } catch (e: unknown) {
      if (generation !== userRequestGeneration.current) return;
      confirmedOwner.current = null;
      setSelected(null);
      setUiError(adminUiErrorMessage(e, t));
    } finally {
      if (generation === userRequestGeneration.current) {
        requestedOwner.current = null;
        userSelectionPending.current = false;
        setLoading(false);
      }
    }
  }

  async function loadHistory(
    id: GlobalId,
    nextCursor: string | null = null,
    append = false,
    readMode: "page" | "display-refresh" = "display-refresh",
  ) {
    if (userSelectionPending.current || confirmedOwner.current !== id) return;
    const generation = ++historyRequestGeneration.current;
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const base = adminPath(
        ADMIN_USERS_GLOBAL_ID_HISTORY_PATH,
        { global_id: id },
      );
      const query = new URLSearchParams();
      query.set("limit", "20");
      if (nextCursor) query.set("cursor", nextCursor);
      const raw = await adminApiRequest<unknown>(
        `${base}?${query.toString()}`,
        "GET", {}, readMode,
      );
      if (generation !== historyRequestGeneration.current) return;
      if (confirmedOwner.current !== id || userSelectionPending.current) return;
      const page = profileHistoryPageSchema.parse(raw);
      // A fresh shared first page need not collapse already expanded history.
      if (!append && readMode === "page" && historyFirstResponse.current?.owner === id
          && historyFirstResponse.current.raw === raw) return;
      if (!append) historyFirstResponse.current = { owner: id, raw };
      setHistoryItems((current) => append ? [...current, ...page.items] : page.items);
      setHistoryCursor(page.next_cursor);
      if (append) historyWindow.revealServerPage();
      else historyWindow.collapse();
    } catch (e: unknown) {
      if (generation === historyRequestGeneration.current) setHistoryError(adminUiErrorMessage(e, t));
    } finally {
      if (generation === historyRequestGeneration.current) setHistoryLoading(false);
    }
  }

  useEffect(() => {
    // Hydrate independently of target selection, including after a fresh
    // Telegram WebView session. Wait for confirmed access before reading IDs.
    if (!recentOwner || typeof window === "undefined") {
      setRecentIds([]);
      return;
    }
    const restore = () => {
      if (cachedAdminView(recentOwner) === "allowed") setRecentIds(readRecentAdminUsers(recentOwner));
    };
    restore();
    const onStorage = (event: StorageEvent) => {
      if (event.key === adminRecentUsersKey(recentOwner) || event.key === null) restore();
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [recentOwner]);

  useEffect(() => {
    if (!adminOwner || !access || !router.isReady || !selectionRestored || typeof window === "undefined") return;
    const queryId = String(router.query.global_id || "").trim();
    const id = /^\d{10}$/.test(queryId) ? queryId : String(selectedGlobalId || "");
    if (/^\d{10}$/.test(id) && id !== String(confirmedOwner.current || "") && id !== requestedOwner.current) {
      setGlobalIdInput(id);
      // Preserve the existing same-session read-only display fallback, but
      // only actual live searches enter the persistent navigation list.
      void loadUser(id, activeTab, access === "allowed" ? "live" : "fresh");
    }
  }, [router.isReady, router.query.global_id, selectionRestored, adminOwner, access]);

  useEffect(() => () => {
    ++userRequestGeneration.current;
    ++historyRequestGeneration.current;
    confirmedOwner.current = null;
    userSelectionPending.current = false;
  }, []);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(""), 3200);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    if (activeTab === "history" && selected) {
      void loadHistory(selected.global_id, null, false, "page");
    }
  }, [activeTab, selected?.global_id, historySelectionRevision]);

  function resetUserSelection() {
    ++userRequestGeneration.current;
    userSelectionPending.current = false;
    confirmedOwner.current = null;
    requestedOwner.current = null;
    inputOwner.current = "";
    setLoading(false);
    setProviderLoading(false);
    setProviderSubject("");
    clearGlobalId();
    setGlobalIdInput("");
    setSelected(null);
    setUiError("");
    setNotice("");
    setTransferConfirmed(false);
    setTransferIdempotencyKey("");
    setPanelConfirmed(false);
    setPanelIdempotencyKey("");
    setHistoryItems([]);
    setHistoryCursor(null);
    historyRequestGeneration.current++;
    historyFirstResponse.current = null;
    setHistoryLoading(false);
    setHistoryError(null);
    void router.replace({ pathname: "/admin/users" }, undefined, { shallow: true, scroll: false });
  }

  const balances = useMemo(() => {
    if (!selected) return null;
    const main = String(selected.main_balance ?? "0");
    const bonus = String(selected.bonus_balance ?? "0");
    return { main, bonus, total: sumScaledDown(main, bonus, 8) };
  }, [selected]);

  const normalizedAmount = normalAmount(transfer.amount);
  const transferPreview = useMemo(() => {
    if (!selected) return null;
    try {
      const amount = toScaledBigintDown(normalizedAmount, 8);
      if (amount <= 0n) return null;
      const beforeRaw = transfer.balance === "bonus"
        ? selected.bonus_balance
        : selected.main_balance;
      const before = toScaledBigintDown(beforeRaw, 8);
      const after = transfer.direction === "credit"
        ? before + amount
        : before - amount;
      return {
        before: fromScaledBigint(before, 8),
        after: fromScaledBigint(after, 8),
        valid: after >= 0n,
      };
    } catch {
      return null;
    }
  }, [normalizedAmount, selected, transfer.balance, transfer.direction]);

  const panelPreview = useMemo(() => {
    if (!balances) return null;
    const before = toScaledBigintDown(balances.total, 8);
    const cost = toScaledBigintDown(PANEL_PRICE_EFHC, 8);
    return {
      before: fromScaledBigint(before, 8),
      after: fromScaledBigint(before - cost, 8),
      valid: before >= cost,
    };
  }, [balances]);

  const selectionConfirmed = Boolean(selected && globalId === String(selected.global_id) && !loading && !providerLoading);
  const canTransfer = Boolean(
    selected && selectionConfirmed &&
    transferConfirmed &&
    transferPreview?.valid &&
    transfer.reason.trim(),
  );

  async function applyTransfer() {
    if (!selected || !canTransfer || userSelectionPending.current || actionInFlight.current || confirmedOwner.current !== selected.global_id || inputOwner.current !== String(selected.global_id)) return;
    actionInFlight.current = true;
    const selectionGeneration = userRequestGeneration.current;
    const owner = selected.global_id;
    setBusyAction("transfer");
    setUiError("");
    try {
      const idem = transferIdempotencyKey || newIdempotencyKey();
      if (!transferIdempotencyKey) setTransferIdempotencyKey(idem);
      await adminApiRequest(ADMIN_TRANSFER_PATH, "POST", {
        idempotencyKey: idem,
        body: {
          global_id: selected.global_id,
          direction: transfer.direction,
          balance: transfer.balance,
          amount: normalizedAmount,
          reason: transfer.reason.trim(),
        },
      });
      const message = transfer.direction === "credit"
        ? `${formatD8ToHuman(normalizedAmount)} ${transfer.balance === "bonus" ? "EFHCb" : "EFHCm"} переведено`
        : `${formatD8ToHuman(normalizedAmount)} ${transfer.balance === "bonus" ? "EFHCb" : "EFHCm"} списано`;
      if (selectionGeneration === userRequestGeneration.current && inputOwner.current === String(owner)) {
        const refresh = loadUser(String(owner));
        const refreshGeneration = userRequestGeneration.current;
        await refresh;
        showNotice(refreshGeneration === userRequestGeneration.current ? message : `${message} · Global ID ${owner}`);
      } else {
        showNotice(`${message} · Global ID ${owner}`);
      }
    } catch (e: unknown) {
      if (selectionGeneration === userRequestGeneration.current && inputOwner.current === String(owner)) setUiError(adminUiErrorMessage(e, t));
      else showNotice(`${adminUiErrorMessage(e, t)} · Global ID ${owner}`);
    } finally {
      actionInFlight.current = false;
      setBusyAction("");
    }
  }

  async function activatePaidPanel() {
    if (!selected || !panelConfirmed || !panelPreview?.valid || !selectionConfirmed || userSelectionPending.current || actionInFlight.current || confirmedOwner.current !== selected.global_id || inputOwner.current !== String(selected.global_id)) return;
    actionInFlight.current = true;
    const selectionGeneration = userRequestGeneration.current;
    const owner = selected.global_id;
    setBusyAction("panel");
    setUiError("");
    try {
      const idem = panelIdempotencyKey || newIdempotencyKey();
      if (!panelIdempotencyKey) setPanelIdempotencyKey(idem);
      await adminApiRequest(
        adminPath(
          ADMIN_USERS_GLOBAL_ID_PANELS_ACTIVATE_PATH,
          { global_id: selected.global_id },
        ),
        "POST",
        { idempotencyKey: idem, body: {} },
      );
      const message = "Панель активирована";
      if (selectionGeneration === userRequestGeneration.current && inputOwner.current === String(owner)) {
        const refresh = loadUser(String(owner));
        const refreshGeneration = userRequestGeneration.current;
        await refresh;
        showNotice(refreshGeneration === userRequestGeneration.current ? message : `${message} · Global ID ${owner}`);
      } else {
        showNotice(`${message} · Global ID ${owner}`);
      }
    } catch (e: unknown) {
      if (selectionGeneration === userRequestGeneration.current && inputOwner.current === String(owner)) setUiError(adminUiErrorMessage(e, t));
      else showNotice(`${adminUiErrorMessage(e, t)} · Global ID ${owner}`);
    } finally {
      actionInFlight.current = false;
      setBusyAction("");
    }
  }

  async function resolveProviderUser() {
    const subject = providerSubject.trim();
    if (!subject || providerLoading) return;
    const generation = beginUserSelection();
    confirmedOwner.current = null;
    requestedOwner.current = null;
    setSelected(null);
    setLoading(false);
    setProviderLoading(true);
    setUiError("");
    try {
      const query = new URLSearchParams({ q: subject });
      const resolved = await adminApiRequest<{ global_id: GlobalId }>(
        `${ADMIN_USERS_RESOLVE_PROVIDER_PATH}?${query.toString()}`,
        "GET",
        {},
        "live",
      );
      if (generation !== userRequestGeneration.current) return;
      setProviderSubject("");
      await loadUser(String(resolved.global_id), "profile");
    } catch (e: unknown) {
      if (generation === userRequestGeneration.current) setUiError(adminUiErrorMessage(e, t));
    } finally {
      if (generation === userRequestGeneration.current) {
        userSelectionPending.current = false;
        setProviderLoading(false);
      }
    }
  }

  if (!ctx.canRenderAdminPage && typeof ctx.isAdmin === "boolean" && !ctx.isAdmin) {
    return (
      <div className="efhc-profile-page efhc-admin-user-profile" data-admin-page-marker="ADM-01" data-eam-family="EAM-ADMIN-001">
        <TelegramEmptyState title="Пользователь" detail="Доступ запрещён." />
      </div>
    );
  }

  const username = selected ? userLabel(selected.username) : "Пользователь";
  const publicSocialHandles = (selected?.public_social_handles ?? []).filter(item =>
    Object.prototype.hasOwnProperty.call(socialProviderLabels, item.provider) && /^[A-Za-z0-9_.-]{1,64}$/.test(item.username));
  const level = selected ? getUserLevel(selected.total_generated_kwh || "0") : "—";
  const isActive = Boolean(selected && selected.active_panels_count > 0);
  const isVip = Boolean(selected?.is_vip);

  return (
    <div
      className="efhc-profile-page efhc-admin-user-profile"
      data-admin-user-profile="profile-composition"
      data-admin-bottom-nav-policy="player-nav-excluded"
      data-admin-page-marker="ADM-01"
      data-eam-family="EAM-ADMIN-001"
    >
      <div className="efhc-profile-topbar" data-eam-family="EAM-ADMIN-002">
        <button
          type="button"
          onClick={() => activeTab === "profile" ? navigateBackWithinApp(router) : setTab("profile")}
        >
          ← Назад
        </button>
        <strong>Пользователь</strong>
        <div className="efhc-profile-topbar_actions">
          {!ctx.adminHeaderNavigation ? <button type="button" onClick={() => void router.push("/admin")}>☰ Меню</button> : <AdminRefreshButton onRefresh={() => { if (selected) return loadUser(String(selected.global_id), activeTab, "live"); }} busy={loading || Boolean(busyAction) || !selected} />}
        </div>
      </div>

      <Card className="efhc-profile-action-card p-3" data-eam-family="EAM-ADMIN-008" data-admin-selected-global-id={selectedGlobalId || "none"} data-admin-global-id-search-canon="v435">
        <div className="grid gap-2">
          <label className="efhc-admin-user-field-label" htmlFor="adminUsersGlobalId">Global ID</label>
          <input
            id="adminUsersGlobalId"
            className="efhc-input w-full"
            inputMode="numeric"
            pattern="[0-9]*"
            maxLength={10}
            placeholder="Global ID"
            value={globalIdInput}
            onChange={(e) => {
              const value = e.target.value.replace(/\D/g, "").slice(0, 10);
              inputOwner.current = value;
              if (userSelectionPending.current && value !== requestedOwner.current) {
                ++userRequestGeneration.current;
                ++historyRequestGeneration.current;
                userSelectionPending.current = false;
                requestedOwner.current = null;
                setLoading(false);
                setProviderLoading(false);
                setHistoryLoading(false);
              }
              setGlobalIdInput(value);
              if (value !== String(confirmedOwner.current || "")) {
                setTransferConfirmed(false);
                setTransferIdempotencyKey("");
                setPanelConfirmed(false);
                setPanelIdempotencyKey("");
              }
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && validGlobalId) void loadUser(globalId);
            }}
          />
          <div className="grid grid-cols-2 gap-2">
            <Button variant="secondary" className="w-full min-w-0" disabled={!globalIdInput && !selectedGlobalId && !providerSubject && !loading && !providerLoading} onClick={resetUserSelection}>
              Сбросить
            </Button>
            <Button variant="secondary" className="efhc-admin-user-search-button w-full min-w-0" disabled={!validGlobalId} onClick={() => void loadUser(globalId)}>
              {loading ? t("common.loading") : "Найти"}
            </Button>
          </div>
        </div>
        {recentOwner ? (
          <div className="mt-3 flex flex-wrap items-center gap-2" data-admin-recent-users="true">
            <span className="text-xs text-[color:var(--tg-hint)]">Недавние</span>
            {recentGlobalIds.length === 0 ? <span className="text-xs text-[color:var(--tg-hint)]">—</span> : null}
            {recentGlobalIds.map((id) => (
              <button
                key={id}
                type="button"
                data-admin-recent-global-id="true"
                className="rounded-full border border-[color:var(--tg-hint)]/20 px-2.5 py-1 text-xs font-semibold"
                onClick={() => selectRecentUser(id)}
              >
                {id}
              </button>
            ))}
          </div>
        ) : null}
      </Card>

      <section
        className="efhc-profile-hero"
        data-profile-hero-layout="three-line"
        data-profile-hero-size="vertical-fit"
      >
        {selected ? (
          <div className="efhc-profile-avatar grid place-items-center" data-admin-selected-avatar={selected.global_id} aria-hidden="true">
            <UnifiedAvatar key={selected.global_id} value={resolveDisplayAvatar(selected.avatar)} fillPhoto />
          </div>
        ) : <div className="efhc-profile-avatar grid place-items-center" aria-hidden="true" />}
        <div className="efhc-profile-identity">
          <div className="efhc-profile-name-row">
            <div className="efhc-profile-name">{username}</div>
          </div>
          <div className="efhc-profile-global-id">
            <span>Global ID -</span>
            <strong>{selected?.global_id || "—"}</strong>
          </div>
          <div className="efhc-profile-third-row" data-profile-status-model="equal-lvl-vip-activ">
            <span className="efhc-profile-status efhc-profile-status--level">
              <span data-i18n-fixed-token="Lvl">Lvl</span> {level}
            </span>
            <span className={`efhc-profile-status ${isVip ? "efhc-profile-status--on" : "efhc-profile-status--off"}`}>
              VIP
            </span>
            <span className={`efhc-profile-status ${isActive ? "efhc-profile-status--on" : "efhc-profile-status--off"}`}>
              Activ
            </span>
          </div>
        </div>
      </section>

        <div className={userTabsStyles.tabs} role="group" aria-label="Разделы пользователя" data-eam-family="EAM-ADMIN-007" data-admin-user-tabs="true">
          {([["profile","Профиль"],["funds","Средства"],["history","Баланс"],["providers","Провайдеры"]] as const).map(([tab,label])=>(
            <button key={tab} className={userTabsStyles.tab} type="button" aria-pressed={activeTab===tab}
              data-admin-user-tab={tab} data-active={activeTab===tab} onClick={()=>setTab(tab)}>
              <span ref={fitAdminLabel}>{label}</span>
            </button>
          ))}
        </div>

      {uiError ? <TelegramEmptyState notification title="Не удалось выполнить действие" detail={uiError} /> : null}

      {!selected && !uiError && activeTab !== "providers" && activeTab !== "history" ? (
        <TelegramEmptyState title="Выберите пользователя" detail="Введите Global ID." />
      ) : null}

      {activeTab === "profile" ? (
        <div className="grid gap-3">
          <div className="efhc-admin-user-stat-grid" data-admin-user-profile-stats="true">
            <article><span ref={fitAdminLabel}>Активные панели</span><strong ref={fitAdminLabel}>{selected ? String(selected.active_panels_count) : "—"}</strong></article>
            <article><span ref={fitAdminLabel}>Сгенерировано · kWh</span><strong ref={fitAdminLabel}>{selected ? format8(selected.total_generated_kwh) : "—"}</strong></article>
            <article><span ref={fitAdminLabel}>Доступно · kWh</span><strong ref={fitAdminLabel}>{selected ? format8(selected.available_kwh) : "—"}</strong></article>
          </div>
          <section className="efhc-card p-3.5 efhc-admin-user-profile-data-static" data-eam-family="EAM-ADMIN-007">
            <div className="efhc-admin-user-section-title">Данные профиля</div>
            <div className="efhc-admin-user-data-grid mt-2 grid gap-1.5 text-sm">
              <div className="flex items-center justify-between gap-3"><span className="text-[color:var(--tg-hint)]">Регистрация</span><strong>{selected ? new Date(selected.created_at).toLocaleString() : "—"}</strong></div>
              <div className="flex items-center justify-between gap-3"><span className="text-[color:var(--tg-hint)]">Последняя активность</span><strong>{selected?.last_seen_at && Number.isFinite(Date.parse(selected.last_seen_at)) ? new Date(selected.last_seen_at).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }) : "—"}</strong></div>
              {selected?.vip_since ? <div className="flex items-center justify-between gap-3"><span className="text-[color:var(--tg-hint)]">VIP с</span><strong>{new Date(selected.vip_since).toLocaleString()}</strong></div> : null}
            </div>
            {publicSocialHandles.length > 0 ? (
              <div className="efhc-admin-user-data-grid efhc-admin-social-handles mt-2 grid gap-1.5 text-sm" data-admin-social-handles="true">
                {publicSocialHandles.map(({provider, username}) => (
                  <div key={provider + ":" + username} className="efhc-admin-social-row">
                    <span className="text-[color:var(--tg-hint)]">{socialProviderLabels[provider]}</span><strong>@{username}</strong>
                  </div>
                ))}
              </div>
            ) : null}
          </section>
        </div>
      ) : null}

      {activeTab === "funds" ? (
        <section className="grid gap-3">
          <div className="efhc-admin-history-balance-stack" data-eam-family="EAM-ADMIN-010" data-history-balances="total-main-bonus">
            <AdminBalanceSummaryRow title="Общий баланс · EFHC" value={balances ? formatD8ToHuman(balances.total) : "—"} tone="neutral" asset="EFHC" />
            <AdminBalanceSummaryRow title="Основной баланс · EFHCm" value={balances ? formatD8ToHuman(balances.main) : "—"} tone="main" asset="EFHCm" />
            <AdminBalanceSummaryRow title="Бонусный баланс · EFHCb" value={balances ? formatD8ToHuman(balances.bonus) : "—"} tone="bonus" asset="EFHCb" />
          </div>

          <SectionCard title="Перевести / забрать средства" eam="EAM-ADMIN-010">
            <div className="efhc-admin-user-form-grid grid gap-2">
              <label className="grid gap-1">
                <span className="text-xs opacity-75">Операция</span>
                <AdminThemedSelect aria-label="Направление операции" className="efhc-input" value={transfer.direction} onChange={(e) => {
                  setTransferConfirmed(false);
                  setTransferIdempotencyKey("");
                  setTransfer((prev) => ({ ...prev, direction: e.target.value as TransferDirection }));
                }}>
                  <option value="credit">Перевести пользователю</option>
                  <option value="debit">Забрать у пользователя</option>
                </AdminThemedSelect>
              </label>
              <label className="grid gap-1">
                <span className="text-xs opacity-75">Назначение</span>
                <AdminThemedSelect aria-label="Баланс" className="efhc-input" value={transfer.balance} onChange={(e) => {
                  setTransferConfirmed(false);
                  setTransferIdempotencyKey("");
                  setTransfer((prev) => ({ ...prev, balance: e.target.value as TransferBalance }));
                }}>
                  <option value="bonus">EFHCb</option>
                  <option value="main">EFHCm</option>
                </AdminThemedSelect>
              </label>
              <label className="grid gap-1">
                <span className="text-xs opacity-75">Сумма EFHC</span>
                <input className="efhc-input" inputMode="decimal" value={transfer.amount} onChange={(e) => {
                  setTransferConfirmed(false);
                  setTransferIdempotencyKey("");
                  setTransfer((prev) => ({ ...prev, amount: e.target.value }));
                }} />
              </label>
              <label className="grid gap-1">
                <span className="text-xs opacity-75">Комментарий</span>
                <input className="efhc-input" value={transfer.reason} onChange={(e) => {
                  setTransferConfirmed(false);
                  setTransferIdempotencyKey("");
                  setTransfer((prev) => ({ ...prev, reason: e.target.value }));
                }} />
              </label>
            </div>
              <div className={`efhc-admin-user-data-grid mt-3 grid gap-1.5 text-sm ${transferPreview && !transferPreview.valid ? "efhc-admin-user-invalid-preview" : ""}`}>
                <div className="flex items-center justify-between gap-3">
                  <span className="text-[color:var(--tg-hint)]">Баланс до</span>
                  <strong ref={fitAdminLabel} data-admin-exact-amount="true">{transferPreview ? formatD8ToHuman(transferPreview.before) : "—"} {transfer.balance === "bonus" ? "EFHCb" : "EFHCm"}</strong>
                </div>
                <div className="mt-1 flex items-center justify-between gap-3">
                  <span className="text-[color:var(--tg-hint)]">После операции</span>
                  <strong ref={fitAdminLabel} data-admin-exact-amount="true">{transferPreview ? formatD8ToHuman(transferPreview.after) : "—"} {transfer.balance === "bonus" ? "EFHCb" : "EFHCm"}</strong>
                </div>
              </div>
            <label className="mt-3 flex items-start gap-2 text-xs">
              <input
                type="checkbox"
                checked={transferConfirmed}
                disabled={!selectionConfirmed}
                onChange={(e) => {
                  const checked = e.target.checked;
                  setTransferConfirmed(checked);
                  setTransferIdempotencyKey(checked ? newIdempotencyKey() : "");
                }}
              />
              <span>Подтверждаю операцию для Global ID {selected?.global_id || "—"}.</span>
            </label>
            <Button
              className="mt-3 w-full"
              disabled={busyAction !== "" || !canTransfer}
              onClick={() => void applyTransfer()}
            >
              {busyAction === "transfer"
                ? t("admin.working")
                : transfer.direction === "credit"
                  ? "Перевести"
                  : "Забрать"}
            </Button>
          </SectionCard>

          <SectionCard title="Активировать панель" eam="EAM-ADMIN-010">
            <div className="efhc-admin-user-data-grid grid gap-2">
              <div className="flex items-center justify-between gap-3">
                <span className="text-sm text-[color:var(--tg-hint)]">Стоимость</span>
                <strong ref={fitAdminLabel} data-admin-exact-amount="true">{formatD8ToHuman(PANEL_PRICE_EFHC)} EFHC</strong>
              </div>
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-sm text-[color:var(--tg-hint)]">Баланс до</span>
                    <strong ref={fitAdminLabel} data-admin-exact-amount="true">{panelPreview ? formatD8ToHuman(panelPreview.before) : "—"} EFHC</strong>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-sm text-[color:var(--tg-hint)]">После активации</span>
                    <strong ref={fitAdminLabel} data-admin-exact-amount="true">{panelPreview ? formatD8ToHuman(panelPreview.after) : "—"} EFHC</strong>
                  </div>
            </div>
            <label className="mt-3 flex items-start gap-2 text-xs">
              <input
                type="checkbox"
                checked={panelConfirmed}
                disabled={!selectionConfirmed}
                onChange={(e) => {
                  const checked = e.target.checked;
                  setPanelConfirmed(checked);
                  setPanelIdempotencyKey(checked ? newIdempotencyKey() : "");
                }}
              />
              <span>Подтверждаю активацию панели для Global ID {selected?.global_id || "—"}.</span>
            </label>
            <Button
              className="mt-3 w-full"
              disabled={busyAction !== "" || !selectionConfirmed || !panelConfirmed || !panelPreview?.valid}
              onClick={() => void activatePaidPanel()}
            >
              {busyAction === "panel" ? t("admin.working") : "Активировать панель"}
            </Button>
          </SectionCard>
        </section>
      ) : null}

      {selected && balances && activeTab === "history" ? (
        <section className="efhc-admin-user-history-surface grid gap-3" data-eam-family="EAM-HISTORY-001">
            <AdminUserHistorySection
              investigationGlobalId={selectionConfirmed && !userSelectionPending.current && confirmedOwner.current === selected.global_id ? selected.global_id : undefined}
              totalBalance={formatD8ToHuman(balances.total)}
              mainBalance={formatD8ToHuman(balances.main)}
              bonusBalance={formatD8ToHuman(balances.bonus)}
              items={historyWindow.visibleItems}
              loading={historyLoading}
              error={historyError}
              nextCursor={null}
              activeFilter={historyFilter}
              onFilterChange={setHistoryFilter}
              onRefresh={() => void loadHistory(selected.global_id)}
              onLoadMore={() => {
                if (historyCursor) void loadHistory(selected.global_id, historyCursor, true);
              }}
              reasonLabel={(reason) => balanceHistoryReasonLabel(reason, t)}
            />
            <AdminListExpandControl
              shown={historyWindow.visibleCount}
              total={historyWindow.totalCount}
              hasServerMore={Boolean(historyCursor)}
              loadingMore={historyLoading}
              onExpand={() => {
                if (historyWindow.hasMore) historyWindow.expand();
                else if (historyCursor) void loadHistory(selected.global_id, historyCursor, true);
              }}
              onCollapse={historyWindow.collapse}
            />
        </section>
      ) : null}

      {activeTab === "history" && (!selected || !balances) ? (
        <section className="efhc-admin-user-history-surface grid gap-3" data-eam-family="EAM-HISTORY-001">
          <AdminUserHistorySection
            awaitingUser
            totalBalance="—"
            mainBalance="—"
            bonusBalance="—"
            items={[]}
            loading={false}
            error={null}
            nextCursor={null}
            activeFilter={historyFilter}
            onFilterChange={setHistoryFilter}
            onRefresh={() => {}}
            onLoadMore={() => {}}
            reasonLabel={(reason) => balanceHistoryReasonLabel(reason, t)}
          />
        </section>
      ) : null}

      {activeTab === "providers" ? (
        <SectionCard title="Провайдеры" eam="EAM-ADMIN-009">
          <div className="efhc-admin-user-provider-grid grid gap-2">
            <input
              className="efhc-input w-full"
              value={providerSubject}
              maxLength={512}
              disabled={providerLoading}
              onChange={(e) => setProviderSubject(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && providerSubject.trim()) void resolveProviderUser();
              }}
              placeholder="Global ID, @username, TON, ID провайдера"
              autoComplete="off"
            />
            <Button
              variant="secondary"
              className="efhc-admin-user-search-button"
              disabled={!providerSubject.trim() || providerLoading}
              onClick={() => void resolveProviderUser()}
            >
              <span ref={fitAdminLabel}>{providerLoading ? t("common.loading") : "Найти пользователя"}</span>
            </Button>
          </div>
        </SectionCard>
      ) : null}

      {notice ? (
        <div
          data-admin-feedback="notice"
          className="fixed bottom-5 left-1/2 z-[120] w-[min(92vw,360px)] -translate-x-1/2 rounded-2xl border px-4 py-3 text-center text-sm"
          role="status"
          aria-live="polite"
        >
          {notice}
        </div>
      ) : null}
    </div>
  );
}
