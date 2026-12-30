import { Address } from "@ton/core";
import { LoadingIndicator } from "../../components/ui/LoadingIndicator";
import { adminGlobalIdValue, adminGlobalIdCaption } from "../../lib/adminGlobalIdDisplay";
import { publicRuntimeValue } from "../../lib/public-runtime";
import { publicRecipientAddress } from "../../lib/ton/publicRecipientAddress";
import { createWithdrawQueueReadGate } from "../../lib/withdrawQueueReadGate";
import styles from "../../styles/admin-withdrawals.module.css";
import { useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import React, { useContext, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/router";
import Link from "next/link";
import { AdminPage } from "../../components/admin/AdminPage";
import { LayoutContext } from "../../components/Layout";
import { AdminCompactOperationList } from "../../components/admin/AdminCompactOperationList";
import { AdminPromptModal } from "../../components/admin/AdminPromptModal";
import { AdminListShell } from "../../components/admin/AdminListShell";
import { AdminListExpandControl, useAdminListWindow } from "../../components/admin/AdminListWindow";
import { AdminWithdrawalsMobileDecisionPanel } from "../../components/admin/AdminWithdrawalsMobileDecisionPanel";
import { AdminKpiCard } from "../../components/admin/AdminDashboardUiKit";
import { Button } from "../../components/ui/Button";
import { Modal } from "../../components/ui/Modal";
import {
  adminPath,
  ADMIN_REPORTS_WITHDRAWALS_PATH,
  ADMIN_WITHDRAWALS_PATH,
  ADMIN_WITHDRAWALS_REQUEST_ID_PAYOUT_RESERVE_PATH,
  ADMIN_WITHDRAWALS_REQUEST_ID_PAYOUT_EVIDENCE_PATH,
  ADMIN_WITHDRAWALS_REQUEST_ID_PAYOUT_RESERVATION_PATH,
  ADMIN_WITHDRAW_OUTCOME_PREVIEW_PATH,
  ADMIN_USERS_GLOBAL_ID_PATH,
  type AdminWithdrawPayoutReservation,
  type AdminDomainReportResponse,
  type AdminWithdrawOutcomePreviewResponse,
} from "../../lib/api/generated/adminSeams";
import {
  ensureAdminWithdrawApproveRequest,
  ensureAdminWithdrawPayoutReserveRequest,
  ensureAdminWithdrawPayoutRejectionRequest,
  ensureAdminWithdrawRejectRequest,
  parseAdminWithdrawalListResponse,
  parseAdminWithdrawActionResponse,
  parseAdminWithdrawOutcomePreviewResponse,
  parseAdminWithdrawPayoutReservationResponse,
} from "../../lib/api/generated/adminSeamValidators";
import { useT } from "../../hooks/useT";
import { useAdminPageGlobalIdSelection } from "../../hooks/admin/useAdminPageGlobalIdSelection";
import { cmp8, formatD8ToHuman } from "../../lib/format";
import { downloadNativeAdminLog } from "../../services/adminLogExport.service";
import { isGlobalId, parseGlobalId, type GlobalId } from "../../types/identity";
import {
  adminWithdrawStatusLabel,
} from "../../lib/humanLabels";
import {
  bindEfhcWithdrawPayoutIntent,
  buildEfhcWithdrawStructuredJettonTx,
  buildEfhcWithdrawTonConnectTx,
  tonConnectWalletSupportsJettonItems,
} from "../../lib/ton/efhc-withdraw-transfer";
import { TelegramEmptyState } from "../../components/ui/telegram/TelegramEmptyState";
import { TelegramInfoBlock } from "../../components/ui/telegram/TelegramInfoBlock";
import { adminSafeLoadError, adminUiErrorMessage } from "../../lib/adminError";
import { useWalletProvider, WalletAdapterUnavailableError, WalletUserRejectedError } from "../../lib/wallet-provider";
import { TonConnectNotDispatchedError } from "../../lib/tonconnect";
import { getAuthAuthorizationHeader } from "../../lib/auth-session";
import { isDbId, type DbId } from "../../types/db-id";

type Withdrawal = ReturnType<typeof parseAdminWithdrawalListResponse>[number];

type PendingAction = { kind: "reject"; item: Withdrawal };
const WITHDRAW_REJECTION_COMMENT = "Заявка на вывод отклонена";

type WalletPayoutAttempt = {
  requestId: string;
  idempotencyKey: string;
  payoutRef: string;
  walletProvider: string;
  senderWalletAddress: string;
  boc: string | null;
  traceId: string | null;
  confirmedAt: string;
};

const WITHDRAW_PAYOUT_ATTEMPT_STORAGE_KEY =
  "efhc.admin.withdraw.payout-attempt.v401";

function readWalletPayoutAttempts(): Record<string, WalletPayoutAttempt> {
  if (typeof window === "undefined") return {};
  try {
    const raw = JSON.parse(
      window.localStorage.getItem(WITHDRAW_PAYOUT_ATTEMPT_STORAGE_KEY) || "{}",
    );
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
    const out: Record<string, WalletPayoutAttempt> = {};
    for (const [key, value] of Object.entries(raw)) {
      if (!value || typeof value !== "object" || Array.isArray(value)) continue;
      const item = value as Partial<WalletPayoutAttempt>;
      if (String(item.requestId || "") !== String(key)) continue;
      if (!item.idempotencyKey || !item.payoutRef || !item.walletProvider) continue;
      if (!item.senderWalletAddress || !item.confirmedAt) continue;
      out[String(key)] = {
        requestId: String(item.requestId),
        idempotencyKey: String(item.idempotencyKey),
        payoutRef: String(item.payoutRef),
        walletProvider: String(item.walletProvider),
        senderWalletAddress: String(item.senderWalletAddress),
        boc: typeof item.boc === "string" ? item.boc : null,
        traceId: typeof item.traceId === "string" ? item.traceId : null,
        confirmedAt: String(item.confirmedAt),
      };
    }
    return out;
  } catch {
    return {};
  }
}

function writeWalletPayoutAttempts(
  attempts: Record<string, WalletPayoutAttempt>,
) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      WITHDRAW_PAYOUT_ATTEMPT_STORAGE_KEY,
      JSON.stringify(attempts),
    );
  } catch {
    // In-memory state remains available for the current page lifetime.
  }
}

function samePayoutAddress(left: string, right: string): boolean {
  try { return Address.parse(left).equals(Address.parse(right)); }
  catch { return false; }
}

function newIdk(prefix: string) {
  const c: any = globalThis.crypto;
  const fallback = `${Date.now()}-${Math.random()}`;
  const uuid = c?.randomUUID ? c.randomUUID() : fallback;
  return `${prefix}:${uuid}`;
}

function withdrawCompactDate(value: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

type WithdrawalExportFormat = "json" | "csv" | "txt" | "xlsx";

function assertWithdrawalScope(rows: Withdrawal[], selectedGlobalId: string, status: string): Withdrawal[] {
  if (selectedGlobalId && rows.some((item) => String(item.global_id || "").trim() !== selectedGlobalId)) {
    throw new Error("admin_withdrawals_global_id_scope_violation");
  }
  if (status && rows.some((item) => String(item.status).toUpperCase() !== status)) {
    throw new Error("admin_withdrawals_status_scope_violation");
  }
  return rows;
}


type WithdrawalInvestigation = { globalId: GlobalId; requestId: DbId };

export default function AdminWithdrawalsPage() {
  const router = useRouter();
  if (!router.isReady) return <AdminPage title="Выплаты" backHref="/admin" refreshBankSnapshot={false}><LoadingIndicator /></AdminPage>;
  const id = router.query.global_id;
  const requestId = router.query.request_id;
  if (requestId !== undefined) {
    if (!isGlobalId(id) || !isDbId(requestId)) {
      return <AdminPage title="Выплаты" backHref="/admin" refreshBankSnapshot={false}><TelegramEmptyState title="Некорректный запрос заявки" detail="Укажите Global ID и точный ID заявки." /></AdminPage>;
    }
    return <AdminWithdrawalsContent key={`${id}:${requestId}`} investigation={{ globalId: id, requestId }} />;
  }
  return <AdminWithdrawalsContent key="withdrawals-queue" />;
}

function AdminWithdrawalsContent({ investigation }: { investigation?: WithdrawalInvestigation }) {
  const router = useRouter();
  const adminApiRequest = useAdminLinkedTransport();
  const t = useT();
  const { openAdminPayoutWallet } = useContext(LayoutContext);
  const { selectedGlobalId, restored, rememberGlobalId, clearGlobalId } =
    useAdminPageGlobalIdSelection("withdrawals");
  const [globalIdInput, setGlobalIdInput] = useState("");
  const [globalIdError, setGlobalIdError] = useState<string | null>(null);
  const [globalIdSearching, setGlobalIdSearching] = useState(false);
  const [exporting, setExporting] = useState<WithdrawalExportFormat | "">("");
  const [exportError, setExportError] = useState<string | null>(null);
  const [items, setItems] = useState<Withdrawal[]>([]);
  const [dashboardReport, setDashboardReport] =
    useState<AdminDomainReportResponse | null>(null);
  const [dashboardError, setDashboardError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState<string>("PENDING");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<PendingAction | null>(null);
  const {
    activeAdapterId,
    session: walletSession,
    address: walletAddress,
    restoreSettled,
    providerName: walletProviderName,
    modalOpened: payoutWalletModalOpened,
    sendTransaction,
  } = useWalletProvider();
  const [payingId, setPayingId] = useState<DbId | null>(null);
  const payoutBusy = useRef(false);
  const pendingWalletPayout = useRef<{ id: DbId; authorization: string; expiresAt: number; opened: boolean; awaitingRestore?: boolean } | null>(null);
  const currentPayoutWallet = useRef(walletSession);
  currentPayoutWallet.current = walletSession;
  const [walletRouteNotice, setWalletRouteNotice] = useState<string | null>(null);
  const [walletPayoutAttempts, setWalletPayoutAttempts] = useState<
    Record<string, WalletPayoutAttempt>
  >(() => readWalletPayoutAttempts());
  const [serverReservedIds, setServerReservedIds] = useState<Record<string, boolean>>({});
  const [decisionOpen, setDecisionOpen] = useState(false);
  const [selectedId, setSelectedId] = useState<DbId | null>(null);
  const [previewMode, setPreviewMode] = useState<string>("auto");
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [preview, setPreview] =
    useState<AdminWithdrawOutcomePreviewResponse | null>(null);
  const selectedGlobalIdText = investigation?.globalId ?? String(selectedGlobalId || "").trim();
  const [withdrawalHasMore, setWithdrawalHasMore] = useState(false);
  const [withdrawalNextOffset, setWithdrawalNextOffset] = useState(20);
  const [withdrawalLoadingMore, setWithdrawalLoadingMore] = useState(false);

  const query = useMemo(() => {
    const q = new URLSearchParams();
    if (selectedGlobalIdText) q.set("global_id", selectedGlobalIdText);
    if (investigation) {
      q.set("request_id", investigation.requestId);
      q.set("limit", "1");
    } else {
      if (status) q.set("status", status);
      q.set("limit", "21");
    }
    q.set("offset", "0");
    return q.toString();
  }, [selectedGlobalIdText, status, investigation]);

  const [loadedScope, setLoadedScope] = useState<{ query: string; transport: typeof adminApiRequest } | null>(null);
  const activeScope = useRef({ query, transport: adminApiRequest, restored });
  activeScope.current = { query, transport: adminApiRequest, restored };
  const queueActive = useRef(false);
  const queueGate = useRef(createWithdrawQueueReadGate());
  const scopeReady = restored && loadedScope !== null && loadedScope.query === query && loadedScope.transport === adminApiRequest;
  // Old rows are never visible under a newly selected filter or owner context.
  const scopedItems = useMemo(() => scopeReady ? items : [], [scopeReady, items]);
  const withdrawalWindow = useAdminListWindow(scopedItems, query);
  const queueLoading = !scopeReady || loading;
  const previewEpoch = useRef(0);
  const isScopeCurrent = () => queueActive.current && activeScope.current.restored &&
    activeScope.current.query === query && activeScope.current.transport === adminApiRequest;

  async function load() {
    if (!isScopeCurrent()) return;
    const token = queueGate.current.begin();
    const isCurrent = () => isScopeCurrent() && queueGate.current.isCurrent(token);
    setLoading(true);
    setError(null);
    setWithdrawalHasMore(false);
    setWithdrawalLoadingMore(false);
    setWithdrawalNextOffset(20);
    try {
      const res = await adminApiRequest<unknown>(
        `${ADMIN_WITHDRAWALS_PATH}?${query}`,
        "GET",
      );
      if (!isCurrent()) return;
      const rows = assertWithdrawalScope(
        parseAdminWithdrawalListResponse(res),
        selectedGlobalIdText,
        investigation ? "" : status,
      );
      if (investigation && (rows.length > 1 || rows.some(row => row.id !== investigation.requestId))) {
        throw new Error("admin_withdrawals_request_scope_violation");
      }
      if (!payoutBusy.current) {
        // A successfully refreshed server list can report a safely released
        // expired attempt. Never discard a locally stored signed BOC.
        for (const row of rows) {
          if (row.payout_pending_confirmation === false) {
            noteServerReservation(row.id, false);
            const local = walletPayoutAttemptFor(row.id);
            if (local && !local.boc) forgetWalletPayoutAttempt(row.id);
          }
        }
      }
      setItems(rows.slice(0, 20));
      setLoadedScope({ query, transport: adminApiRequest });
      setWithdrawalHasMore(!investigation && rows.length > 20);
      withdrawalWindow.collapse();
    } catch (e: any) {
      if (!isCurrent()) return;
      setItems([]);
      setLoadedScope({ query, transport: adminApiRequest });
      setWithdrawalHasMore(false);
      setError(adminSafeLoadError(e, t));
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }

  async function loadMoreWithdrawals() {
    if (investigation || !scopeReady || loading || !withdrawalHasMore || !isScopeCurrent()) return;
    const token = queueGate.current.beginPage();
    if (token === null) return;
    const isCurrent = () => isScopeCurrent() && queueGate.current.isCurrentPage(token);
    const offset = withdrawalNextOffset;
    setWithdrawalLoadingMore(true);
    setError(null);
    try {
      const q = new URLSearchParams(query);
      q.set("offset", String(offset));
      const raw = await adminApiRequest<unknown>(
        `${ADMIN_WITHDRAWALS_PATH}?${q.toString()}`,
        "GET",
      );
      if (!isCurrent()) return;
      const page = assertWithdrawalScope(parseAdminWithdrawalListResponse(raw), selectedGlobalIdText, status);
      const nextRows = page.slice(0, 20);
      setItems((current) => {
        if (!isScopeCurrent() || !queueGate.current.isCurrent(token)) return current;
        const seen = new Set(current.map((item) => String(item.id)));
        return [...current, ...nextRows.filter((item) => !seen.has(String(item.id)))];
      });
      setWithdrawalHasMore(page.length > 20);
      setWithdrawalNextOffset(offset + 20);
      withdrawalWindow.revealServerPage();
    } catch (e: any) {
      if (isCurrent()) setError(adminSafeLoadError(e, t));
    } finally {
      if (isCurrent()) {
        queueGate.current.finishPage(token);
        setWithdrawalLoadingMore(false);
      }
    }
  }

  async function loadDashboardSnapshots(readMode: "page" | "display-refresh" = "display-refresh") {
    if (investigation) return;
    setDashboardError(null);
    try {
      const report = await adminApiRequest<AdminDomainReportResponse>(
        `${ADMIN_REPORTS_WITHDRAWALS_PATH}?range_hours=168&bucket=day`,
        "GET", {}, readMode,
      );
      setDashboardReport(report);
    } catch (e: any) {
      setDashboardReport(null);
      setDashboardError(adminSafeLoadError(e, t));
    }
  }

  async function applyGlobalId() {
    let parsed;
    try {
      parsed = parseGlobalId(globalIdInput.trim());
    } catch {
      setGlobalIdError("Global ID должен содержать ровно 10 цифр.");
      return;
    }
    setGlobalIdSearching(true);
    setGlobalIdError(null);
    try {
      const raw = await adminApiRequest<{ global_id?: unknown }>(
        adminPath(ADMIN_USERS_GLOBAL_ID_PATH, { global_id: parsed }),
        "GET",
      );
      const proven = parseGlobalId(String(raw?.global_id || ""));
      if (String(proven) !== String(parsed)) {
        throw new Error("admin_withdrawals_global_id_owner_unproven");
      }
      rememberGlobalId(parsed);
      setGlobalIdInput(String(parsed));
      setSelectedId(null);
      setDecisionOpen(false);
    } catch (e: unknown) {
      setGlobalIdError(adminUiErrorMessage(e, t));
    } finally {
      setGlobalIdSearching(false);
    }
  }

  function resetGlobalId() {
    clearGlobalId();
    setGlobalIdInput("");
    setGlobalIdError(null);
    setExportError(null);
    setSelectedId(null);
    setDecisionOpen(false);
  }


  const withdrawalExportScopeReady = restored && !globalIdSearching &&
    globalIdInput.trim() === selectedGlobalIdText &&
    (!selectedGlobalIdText || /^\d{10}$/.test(selectedGlobalIdText));

  async function exportWithdrawalJournal(format: WithdrawalExportFormat) {
    if (exporting || !withdrawalExportScopeReady) return;
    setExporting(format);
    setExportError(null);
    try {
      await downloadNativeAdminLog({
        scope: "withdrawals", format, rows: "all", global_id: selectedGlobalIdText || undefined,
      });
    } catch (e: unknown) {
      setExportError(adminUiErrorMessage(e, t));
    } finally {
      setExporting("");
    }
  }

  async function loadPreview(item: Withdrawal, mode: string = previewMode) {
    const token = ++previewEpoch.current;
    const isCurrent = () => isScopeCurrent() && previewEpoch.current === token;
    setPreviewLoading(true);
    setPreviewError(null);
    try {
      const path = ADMIN_WITHDRAW_OUTCOME_PREVIEW_PATH.replace(
        "{request_id}",
        String(item.id),
      );
      const raw = await adminApiRequest<unknown>(
        `${path}?mode=${encodeURIComponent(mode)}`,
        "GET",
      );
      if (isCurrent()) setPreview(parseAdminWithdrawOutcomePreviewResponse(raw));
    } catch (e: any) {
      if (!isCurrent()) return;
      setPreview(null);
      setPreviewError(adminUiErrorMessage(e, t));
    } finally {
      if (isCurrent()) setPreviewLoading(false);
    }
  }

  useEffect(() => {
    queueActive.current = true;
    if (restored) void load();
    return () => {
      queueActive.current = false;
      queueGate.current.begin();
    };
  }, [query, restored, adminApiRequest]);

  useEffect(() => {
    if (!restored) return;
    void loadDashboardSnapshots("page");
  }, [restored]);

  useEffect(() => {
    if (!restored) return;
    setGlobalIdInput(selectedGlobalIdText);
  }, [restored, selectedGlobalIdText]);

  useEffect(() => {
    if (!scopedItems.length) {
      setSelectedId(null);
      setDecisionOpen(false);
      return;
    }
    if (selectedId !== null && !scopedItems.some((item) => item.id === selectedId)) {
      setSelectedId(null);
      setDecisionOpen(false);
    }
  }, [scopedItems, selectedId]);

  const selectedSummary = pending
    ? [
        `Заявка: №${pending.item.id}`,
        `Global ID: ${adminGlobalIdValue(pending.item.global_id)}`,
        `Сумма: ${formatD8ToHuman(pending.item.amount_efhc)} EFHCm`,
        `Кошелёк: ${publicRecipientAddress(pending.item.external_address || "") || "—"}`,
        `Статус: ${adminWithdrawStatusLabel(pending.item.status)}`,
        ...(previewLoading ? ["Предварительный результат: загрузка…"] : previewError ? ["Не удалось получить предварительный результат."] : preview?.request_id === pending.item.id && preview.preview_mode === (pending.kind === "reject" ? "reject" : "success") ? [`Что увидит пользователь: ${preview.bundle.comment.text}`] : []),
      ].join("\n")
    : "";

  const selected = useMemo(
    () => scopedItems.find((item) => item.id === selectedId) || null,
    [scopedItems, selectedId],
  );

  useEffect(() => {
    if (!selected) {
      setPreview(null);
      setPreviewLoading(false);
      setPreviewError(null);
      return;
    }
    void loadPreview(selected, previewMode);
    return () => { previewEpoch.current++; };
  }, [selected, previewMode]);

  function rememberWalletPayoutAttempt(attempt: WalletPayoutAttempt) {
    const key = String(attempt.requestId);
    const persisted = { ...readWalletPayoutAttempts(), [key]: attempt };
    // Persist synchronously after confirmed Send, before any React state commit.
    writeWalletPayoutAttempts(persisted);
    setWalletPayoutAttempts((current) => ({ ...current, [key]: attempt }));
  }

  function forgetWalletPayoutAttempt(id: DbId) {
    const key = String(id);
    const persisted = readWalletPayoutAttempts();
    if (persisted[key]) {
      delete persisted[key];
      writeWalletPayoutAttempts(persisted);
    }
    setWalletPayoutAttempts((current) => {
      if (!current[key]) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });
  }

  function walletPayoutAttemptFor(id: DbId): WalletPayoutAttempt | null {
    return walletPayoutAttempts[String(id)] || null;
  }

  function noteServerReservation(id: DbId, reserved: boolean) {
    const key = String(id);
    setServerReservedIds((current) => {
      if (Boolean(current[key]) === reserved) return current;
      const next = { ...current };
      if (reserved) next[key] = true;
      else delete next[key];
      return next;
    });
  }

  async function getServerPayoutReservation(
    item: Withdrawal,
  ): Promise<AdminWithdrawPayoutReservation> {
    const raw = await adminApiRequest<unknown>(
      adminPath(ADMIN_WITHDRAWALS_REQUEST_ID_PAYOUT_RESERVATION_PATH, {
        request_id: item.id,
      }),
      "GET",
    );
    const parsed = parseAdminWithdrawPayoutReservationResponse(raw).result;
    noteServerReservation(item.id, parsed.reserved);
    return parsed;
  }

  async function reserveServerPayoutAttempt(
    item: Withdrawal,
    senderWalletAddress: string,
  ): Promise<AdminWithdrawPayoutReservation> {
    const reserveBody = ensureAdminWithdrawPayoutReserveRequest({
      sender_wallet_address: senderWalletAddress,
      wallet_provider: walletProviderName || null,
    });
    const raw = await adminApiRequest<unknown>(
      adminPath(ADMIN_WITHDRAWALS_REQUEST_ID_PAYOUT_RESERVE_PATH, {
        request_id: item.id,
      }),
      "POST",
      {
        idempotencyKey: newIdk(`admin-withdraw-reserve-${item.id}`),
        body: reserveBody,
      },
    );
    const reservation = parseAdminWithdrawPayoutReservationResponse(raw).result;
    noteServerReservation(item.id, reservation.reserved);
    return reservation;
  }

  function validateServerPayoutAttempt(item: Withdrawal, senderWalletAddress: string, reservation: AdminWithdrawPayoutReservation) {
    if (!reservation.reserved || !reservation.idempotency_key || !reservation.payout_ref) {
      throw new Error("WITHDRAWAL_PAYOUT_RESERVATION_INVALID");
    }
    if (!reservation.safe_to_send) {
      throw new Error("WITHDRAWAL_PAYOUT_RECOVERY_REQUIRES_RECONCILIATION");
    }
    if (!reservation.sender_wallet_address || !samePayoutAddress(reservation.sender_wallet_address, senderWalletAddress)) {
      throw new Error("ADMIN_PAYOUT_SENDER_WALLET_MISMATCH");
    }
    if (!reservation.recipient_external_address || !item.external_address || !samePayoutAddress(reservation.recipient_external_address, item.external_address)) {
      throw new Error("WITHDRAWAL_RECIPIENT_AUTHORITY_MISMATCH");
    }
    if (reservation.amount_efhc == null || cmp8(reservation.amount_efhc, item.amount_efhc) !== 0) {
      throw new Error("WITHDRAWAL_AMOUNT_AUTHORITY_MISMATCH");
    }
  }

  function closeDecision() {
    pendingWalletPayout.current = null;
    setDecisionOpen(false);
    setWalletRouteNotice(null);
  }

  function openReject(item: Withdrawal) {
    setPreviewMode("reject");
    setPending({ kind: "reject", item });
  }

  function readPayoutActionResult(raw: unknown): Record<string, unknown> {
    const { result } = parseAdminWithdrawActionResponse(raw);
    if (!result || typeof result !== "object" || Array.isArray(result)) {
      throw new Error("WITHDRAWAL_PAYOUT_EVIDENCE_INVALID");
    }
    const value = result as Record<string, unknown>;
    if (value.ok !== true) throw new Error("WITHDRAWAL_PAYOUT_EVIDENCE_INVALID");
    return value;
  }

  async function refreshPaidCase(item: Withdrawal) {
    forgetWalletPayoutAttempt(item.id);
    noteServerReservation(item.id, false);
    setWalletRouteNotice(null);
    setDecisionOpen(false);
    setStatus("PAID");
    await load();
    await loadDashboardSnapshots();
  }

  async function submitPayoutEvidence(item: Withdrawal, attempt: WalletPayoutAttempt) {
    const body = ensureAdminWithdrawApproveRequest({
      payout_ref: attempt.payoutRef,
      wallet_send_confirmed: true,
      wallet_provider: attempt.walletProvider,
      sender_wallet_address: attempt.senderWalletAddress,
      ...(attempt.boc ? { external_message_boc: attempt.boc } : {}),
    });
    const raw = await adminApiRequest<unknown>(
      adminPath(ADMIN_WITHDRAWALS_REQUEST_ID_PAYOUT_EVIDENCE_PATH, { request_id: item.id }),
      "POST", { idempotencyKey: attempt.idempotencyKey, body },
    );
    const value = readPayoutActionResult(raw);
    if (value.evidence_only !== true || value.safe_to_send === true || !["PENDING", "PAID"].includes(String(value.status))) {
      throw new Error("WITHDRAWAL_PAYOUT_EVIDENCE_INVALID");
    }
    if (value.status === "PAID") {
      await refreshPaidCase(item);
      return null;
    }
    const ref = value.payout_ref;
    const txHash = value.tx_hash;
    if (typeof ref !== "string" || !ref || ref.length > 128 ||
        (txHash != null && (typeof txHash !== "string" || !/^[0-9a-f]{64}$/i.test(txHash)))) {
      throw new Error("WITHDRAWAL_PAYOUT_EVIDENCE_INVALID");
    }
    if (attempt.boc && (typeof value.external_message_hash !== "string" ||
        !/^[0-9a-f]{64}$/i.test(value.external_message_hash))) {
      throw new Error("WITHDRAWAL_EXTERNAL_MESSAGE_REQUIRED");
    }
    // Discard the signed BOC as soon as the server confirms its commitment.
    const updated = { ...attempt, payoutRef: ref, boc: null };
    rememberWalletPayoutAttempt(updated);
    return { attempt: updated, txHash: typeof txHash === "string" ? txHash : null };
  }

  async function recoverPayout(item: Withdrawal, reservation: AdminWithdrawPayoutReservation, justConfirmed?: WalletPayoutAttempt) {
    if (!reservation.reserved || !reservation.idempotency_key || !reservation.payout_ref || !reservation.sender_wallet_address) {
      throw new Error("WITHDRAWAL_PAYOUT_RESERVATION_INVALID");
    }
    const local = justConfirmed ?? walletPayoutAttemptFor(item.id);
    if (local && local.idempotencyKey === reservation.idempotency_key && local.payoutRef === reservation.payout_ref && local.senderWalletAddress === reservation.sender_wallet_address && local.boc && !reservation.external_message_hash) {
      await submitPayoutEvidence(item, local);
    }
    setWalletRouteNotice(null);
    await load();
  }

  async function submitPayoutRejection(item: Withdrawal, reservation: AdminWithdrawPayoutReservation,
    outcome: "user_rejected" | "client_not_dispatched" = "user_rejected") {
    const body = ensureAdminWithdrawPayoutRejectionRequest({
      ...(outcome === "user_rejected"
        ? { wallet_outcome: "user_rejected", wallet_rejection_code: 300 }
        : { wallet_outcome: "client_not_dispatched" }),
      payout_ref: reservation.payout_ref,
      query_id: reservation.query_id,
      sender_wallet_address: reservation.sender_wallet_address,
    });
    const raw = await adminApiRequest<unknown>(
      adminPath(ADMIN_WITHDRAWALS_REQUEST_ID_PAYOUT_EVIDENCE_PATH, { request_id: item.id }),
      "POST", { idempotencyKey: reservation.idempotency_key!, body },
    );
    const value = readPayoutActionResult(raw);
    const recorded = outcome === "user_rejected" ? value.wallet_rejection_recorded : value.client_not_dispatched_recorded;
    if (recorded !== true || value.evidence_only !== true ||
        value.reserved !== false || value.safe_to_send !== false || value.payout_ref !== null ||
        value.tx_hash !== null || String(value.request_id) !== String(item.id) ||
        value.query_id !== reservation.query_id || value.status !== "PENDING") {
      throw new Error("WITHDRAWAL_PAYOUT_EVIDENCE_INVALID");
    }
    // Server acknowledgment, not an error string, makes this attempt reusable.
    noteServerReservation(item.id, false);
    setItems((current) => current.map((row) => row.id === item.id && row.status === "PENDING"
      ? { ...row, payout_pending_confirmation: false } : row));
    setWalletRouteNotice(outcome === "user_rejected" ? "Оплата отменена в кошельке." : null);
    await load();
  }

  async function executeWalletPayout(item: Withdrawal, senderWalletAddress: string, authorization: string) {
    if (!item.external_address) throw new Error("WITHDRAWAL_RECIPIENT_ADDRESS_REQUIRED");
    const stillCurrent = () => {
      const current = currentPayoutWallet.current;
      return getAuthAuthorizationHeader() === authorization && current?.adapterId === "tonconnect" &&
        current.address === senderWalletAddress;
    };
    if (!stillCurrent()) throw new Error("ADMIN_PAYOUT_SENDER_WALLET_MISMATCH");

    const canUseWalletBuiltJetton = tonConnectWalletSupportsJettonItems(currentPayoutWallet.current?.raw);
    const tx = canUseWalletBuiltJetton
      ? buildEfhcWithdrawStructuredJettonTx({
          senderOwnerAddress: senderWalletAddress,
          recipientOwnerAddress: item.external_address,
          amountEfhc: item.amount_efhc,
          feeMessageTonAmount: item.fee_message_ton_amount || "50000000",
          backendJettonMasterAddress: item.jetton_master_address,
          backendJettonDecimals: item.jetton_decimals,
        })
      : await buildEfhcWithdrawTonConnectTx({
          endpoint: publicRuntimeValue("NEXT_PUBLIC_TON_RPC_ENDPOINT") || "https://toncenter.com/api/v2/jsonRPC",
          senderOwnerAddress: senderWalletAddress,
          recipientOwnerAddress: item.external_address,
          amountEfhc: item.amount_efhc,
          feeMessageTonAmount: item.fee_message_ton_amount || "50000000",
        });
    if (!stillCurrent()) throw new Error("ADMIN_PAYOUT_SENDER_WALLET_MISMATCH");

    const reservation = await reserveServerPayoutAttempt(item, senderWalletAddress);
    // Only a newly issued reservation is ours to roll back. Never release a
    // recovered/previous one or change its immutable identity.
    const canRollbackBeforeDispatch = () => reservation.reserved && reservation.safe_to_send &&
      Boolean(reservation.idempotency_key && reservation.payout_ref && reservation.query_id &&
        reservation.sender_wallet_address) && Boolean(getAuthAuthorizationHeader());
    let boundTx: ReturnType<typeof bindEfhcWithdrawPayoutIntent>;
    try {
      validateServerPayoutAttempt(item, senderWalletAddress, reservation);
      if (!stillCurrent()) throw new Error("ADMIN_PAYOUT_SENDER_WALLET_MISMATCH");
      if (!reservation.query_id || !reservation.valid_until) throw new Error("WITHDRAWAL_PAYOUT_INTENT_INVALID");
      boundTx = bindEfhcWithdrawPayoutIntent(tx, {
        queryId: reservation.query_id, validUntil: reservation.valid_until,
        sender: reservation.sender_wallet_address!, recipient: reservation.recipient_external_address!,
        amountEfhc: reservation.amount_efhc!,
      });
    } catch (error) {
      if (canRollbackBeforeDispatch()) await submitPayoutRejection(item, reservation, "client_not_dispatched");
      throw error;
    }
    let transactionResult: Awaited<ReturnType<typeof sendTransaction>>;
    try {
      transactionResult = await sendTransaction(boundTx);
    } catch (error) {
      if (error instanceof WalletUserRejectedError && error.explicitRpcRejection &&
          error.adapterId === "tonconnect" && getAuthAuthorizationHeader() === authorization) {
        await submitPayoutRejection(item, reservation);
        return;
      }
      // These exact errors originate before the official SDK invocation.
      // Any other post-invocation failure may have broadcast.
      if (canRollbackBeforeDispatch() && (error instanceof TonConnectNotDispatchedError ||
          (error instanceof WalletAdapterUnavailableError && error.adapterId === "tonconnect"))) {
        await submitPayoutRejection(item, reservation, "client_not_dispatched");
      }
      throw error;
    }
    const attempt: WalletPayoutAttempt = {
      requestId: String(item.id),
      idempotencyKey: reservation.idempotency_key!,
      payoutRef: reservation.payout_ref!,
      walletProvider: reservation.wallet_provider || walletProviderName || transactionResult.provider || "tonconnect-wallet",
      senderWalletAddress: reservation.sender_wallet_address!,
      boc: transactionResult.boc || null,
      traceId: transactionResult.traceId || null,
      confirmedAt: new Date().toISOString(),
    };
    rememberWalletPayoutAttempt(attempt);
    if (!attempt.boc) {
      setWalletRouteNotice(null);
      await load();
      return;
    }
    await recoverPayout(item, reservation, attempt);
  }

  async function payWithWallet(item: Withdrawal) {
    if (payoutBusy.current || pendingWalletPayout.current || String(item.status).toUpperCase() !== "PENDING") return;
    const authorization = getAuthAuthorizationHeader();
    if (!authorization) {
      setError("ADMIN_PAYOUT_WALLET_UNAVAILABLE");
      return;
    }
    payoutBusy.current = true;
    setPayingId(item.id);
    setError(null);
    setWalletRouteNotice(null);
    try {
      const reservation = await getServerPayoutReservation(item);
      if (reservation.reserved) {
        await recoverPayout(item, reservation);
        return;
      }
      if (walletPayoutAttemptFor(item.id)) {
        throw new Error("WITHDRAWAL_CONFIRMED_ATTEMPT_WITHOUT_SERVER_RESERVATION");
      }
      if (!item.external_address) throw new Error("WITHDRAWAL_RECIPIENT_ADDRESS_REQUIRED");
      // Recovery above is read-only and does not require a live wallet transport.
      if (!restoreSettled || payoutWalletModalOpened) {
        pendingWalletPayout.current = { id: item.id, authorization, expiresAt: Date.now() + 90_000, opened: false, awaitingRestore: true };
        setWalletRouteNotice(t("wallet.connection_waiting"));
        return;
      }

      if (activeAdapterId !== "tonconnect" || !walletSession || !walletAddress) {
        pendingWalletPayout.current = { id: item.id, authorization, expiresAt: Date.now() + 90_000, opened: false };
        setWalletRouteNotice("Выберите кошелёк для оплаты заявки в TON Connect.");
        await openAdminPayoutWallet();
        return;
      }
      // Use the actual SDK wallet, not a persistent verified USER binding.
      await openAdminPayoutWallet();
      await executeWalletPayout(item, walletAddress, authorization);
    } catch (e: any) {
      pendingWalletPayout.current = null;
      setError(adminSafeLoadError(e, t));
    } finally {
      payoutBusy.current = false;
      setPayingId(null);
    }
  }

  useEffect(() => {
    const pending = pendingWalletPayout.current;
    if (!pending) return;
    if (pending.authorization !== getAuthAuthorizationHeader() || Date.now() > pending.expiresAt) {
      pendingWalletPayout.current = null;
      setWalletRouteNotice(null);
      return;
    }
    if (payoutWalletModalOpened) pending.opened = true;
    if (payoutBusy.current || !restoreSettled || payoutWalletModalOpened) return;
    if (pending.awaitingRestore || (activeAdapterId === "tonconnect" && walletSession?.address)) {
      const item = scopedItems.find((entry) => entry.id === pending.id && String(entry.status).toUpperCase() === "PENDING");
      pendingWalletPayout.current = null;
      if (item) void payWithWallet(item);
      else setWalletRouteNotice(null);
    } else if (pending.opened && !payoutWalletModalOpened) {
      pendingWalletPayout.current = null;
      setWalletRouteNotice(null);
    }
  }, [activeAdapterId, walletSession, restoreSettled, payoutWalletModalOpened, payingId, scopedItems]);
  // Expire an interrupted explicit wallet action without requiring another SDK event.
  useEffect(() => {
    const pending = pendingWalletPayout.current;
    if (!pending) return;
    const timer = window.setTimeout(() => {
      if (pendingWalletPayout.current !== pending) return;
      pendingWalletPayout.current = null;
      setWalletRouteNotice(null);
    }, Math.max(0, pending.expiresAt - Date.now()));
    return () => window.clearTimeout(timer);
  }, [walletRouteNotice]);

  // Read-only refresh of the open pending request. A saved TonConnect
  // response is submitted to the server; only missing responses need the scheduler.
  useEffect(() => {
    if (!decisionOpen || !selected || selected.status !== "PENDING" ||
        !(selected.payout_pending_confirmation || serverReservedIds[String(selected.id)])) return;
    const item = selected;
    const local = walletPayoutAttemptFor(item.id);
    if (local?.boc) void getServerPayoutReservation(item).then((reservation) => recoverPayout(item, reservation)).catch(() => {});
    let remaining = 4;
    const timer = window.setInterval(() => {
      if (remaining-- > 0) void load();
      else window.clearInterval(timer);
    }, 30_000);
    return () => window.clearInterval(timer);
  }, [decisionOpen, selected?.id, selected?.status, selected?.payout_pending_confirmation]);

  async function submitAction() {
    if (!pending) return;
    const item = pending.item;
    const reason = WITHDRAW_REJECTION_COMMENT;
    setLoading(true);
    setError(null);
    try {
        const rejectBody = ensureAdminWithdrawRejectRequest({
          reason,
          comment_override: reason,
          comment_auto_translated: false,
        });
        const rejectOut = await adminApiRequest<unknown>(
          `${ADMIN_WITHDRAWALS_PATH}/${item.id}/reject`,
          "POST",
          {
            idempotencyKey: newIdk(`admin-withdraw-reject-${item.id}`),
            body: rejectBody,
          },
        );
        parseAdminWithdrawActionResponse(rejectOut);
        forgetWalletPayoutAttempt(item.id);
        noteServerReservation(item.id, false);
        setStatus("REJECTED");
      setPending(null);
      setDecisionOpen(false);
      setSelectedId(null);
      await loadDashboardSnapshots();
    } catch (e: any) {
      setError(adminSafeLoadError(e, t));
    } finally {
      setLoading(false);
    }
  }

  return (
    <AdminPage
      title={investigation ? "Заявка на вывод" : "Выплаты"}
      compactNavigation
      onRefresh={() => { void load(); if (!investigation) void loadDashboardSnapshots("display-refresh"); }}
      refreshBusy={loading || Boolean(payingId)}
      refreshBankSnapshot={investigation ? false : undefined}
      backHref="/admin"
    >
      {investigation ? (
        <section className="grid gap-2" data-admin-exact-withdrawal="true">
          <div>Global ID {investigation.globalId} · Заявка #{investigation.requestId}</div>
          <Link prefetch={false} href={`/admin/users?${new URLSearchParams({ global_id: investigation.globalId, section: "history" }).toString()}`}>Вернуться в историю</Link>
        </section>
      ) : <>
      <div className="efhc-admin-withdraw-summary-grid efhc-admin-withdraw-mobile_kpis" data-admin-withdraw-summary="true">
        {([
          ["withdrawals-summary-total","Всего заявок","total_count"],
          ["withdrawals-summary-pending","В ожидании","pending_count"],
          ["withdrawals-summary-paid","Выплачено","paid_count"],
          ["withdrawals-summary-rejected","Отклонено","rejected_count"],
        ] as const).map(([id,label,key]) => <AdminKpiCard key={id} instanceId={id} eamFamily="EAM-ADMIN-015" visualPrimitive="ADMIN_SUMMARY_KPI" label={label} value={dashboardReport?.snapshot?.[key] ?? "—"} tone="neutral" />)}
      </div>
      {dashboardError ? <p role="status" data-admin-feedback="error">{dashboardError}</p> : null}
      <Button variant="secondary" className="w-full" onClick={() => void router.push("/admin/withdrawals/analytics")}>Аналитика</Button>

      <section
        className="efhc-admin-withdrawals-tools"
        data-admin-withdrawals-global-id-log-scope="v439"
        aria-label="Поиск Global ID и экспорт журнала выплат"
      >
        <div
          className="grid grid-cols-2 items-end"
          data-admin-selected-global-id={selectedGlobalId || "none"}
          data-admin-search-geometry="global-id-history-search"
          data-admin-withdraw-global-search-scope="v439"
          style={{ gridTemplateColumns: "repeat(2,minmax(0,1fr))", gap: ".45rem" }}
        >
          <label
            className="efhc-admin-withdrawals-global-id-label efhc-admin-withdrawals-global-id-label-v439 col-span-2"
            htmlFor="adminWithdrawGlobalId"
          >
            Global ID
          </label>
          <input
            id="adminWithdrawGlobalId"
            className="efhc-input col-span-2 w-full"
            inputMode="numeric"
            maxLength={10}
            value={globalIdInput}
            onChange={(event) => {
              setGlobalIdInput(event.target.value.replace(/\D/g, "").slice(0, 10));
              if (globalIdError) setGlobalIdError(null);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && globalIdInput.length === 10) void applyGlobalId();
            }}
            placeholder="Global ID — 10 цифр"
            aria-label="Global ID для всего модуля Выплаты"
            style={{ minHeight: "2.25rem", padding: ".52rem .62rem", borderRadius: ".68rem" }}
          />
          <Button
            className="w-full min-w-0"
            variant="secondary"
            disabled={globalIdSearching || (!globalIdInput && !selectedGlobalId)}
            onClick={resetGlobalId}
            style={{ minHeight: "2.25rem", padding: ".52rem .68rem", borderRadius: ".68rem" }}
          >
            Сбросить
          </Button>
          <Button
            className="w-full min-w-0"
            variant="secondary"
            disabled={globalIdSearching || globalIdInput.length !== 10}
            onClick={() => void applyGlobalId()}
            style={{ minHeight: "2.25rem", padding: ".52rem .68rem", borderRadius: ".68rem" }}
          >
            {globalIdSearching ? "Поиск…" : "Найти"}
          </Button>
        </div>
        <div
          className="efhc-admin-withdrawals-export efhc-admin-withdrawals-export-v439"
          data-admin-withdrawals-log-export="json-csv-txt-xlsx"
        >
          {(["json", "csv", "txt", "xlsx"] as WithdrawalExportFormat[]).map((format) => (
            <Button
              key={format}
              className="min-w-0 w-full"
              variant="secondary"
              disabled={Boolean(exporting) || !withdrawalExportScopeReady}
              onClick={() => void exportWithdrawalJournal(format)}
            >
              {exporting === format ? "…" : format.toUpperCase()}
            </Button>
          ))}
        </div>
        {globalIdError ? <p data-admin-feedback="error" role="alert" className="mt-2 text-sm">{globalIdError}</p> : null}
        {exportError ? <p data-admin-feedback="error" role="alert" className="mt-2 text-sm">{exportError}</p> : null}
      </section>

      </>}

      <AdminListShell title={investigation ? "Заявка" : "Очередь заявок"} >
        {!investigation ? (
          <AdminWithdrawalsMobileDecisionPanel status={status} onStatusChange={setStatus} />
        ) : null}
      {!decisionOpen && scopeReady && error ? (
        <TelegramEmptyState
          title={t("admin.admin_withdraw_error_title")}
          detail={error || undefined}
        />
      ) : null}


      {!decisionOpen && walletRouteNotice ? <TelegramInfoBlock title="Оплата заявки" description={walletRouteNotice} /> : null}

      {queueLoading ? <LoadingIndicator /> : null}
      {!queueLoading && !error && scopedItems.length === 0 ? (
        <TelegramEmptyState
          title={t("admin.admin_withdraw_empty_title")}
          detail={t("admin.admin_withdraw_empty_detail")}
        />
      ) : null}
        {scopedItems.length > 0 ? <>
          <div
            className={styles.queue}
            data-eam-family="EAM-ADMIN-015"
            data-withdraw-payout-action="open-decision-modal"
          >
            <AdminCompactOperationList
              className="efhc-admin-withdrawal-payout-list"
              rows={withdrawalWindow.visibleItems.map((w) => ({
                id: w.id,
                operation: `#${w.id} · ${w.status === "PENDING" && (w.payout_pending_confirmation || serverReservedIds[String(w.id)]) ? "Ожидает подтверждения" : adminWithdrawStatusLabel(w.status)}`,
                amount: `${formatD8ToHuman(w.amount_efhc)} EFHCm`,
                subject: adminGlobalIdCaption(w.global_id),
                time: withdrawCompactDate(w.created_at),
                onClick: () => {
                  if (payingId !== null || pendingWalletPayout.current) return;
                  setSelectedId(w.id);
                  setDecisionOpen(true);
                },
                ariaLabel: `Открыть заявку ${w.id}`,
                active: decisionOpen && selectedId === w.id,
              }))}
            />
          </div>
          <AdminListExpandControl
            shown={withdrawalWindow.visibleCount}
            total={withdrawalWindow.totalCount}
            hasServerMore={!queueLoading && withdrawalHasMore}
            loadingMore={queueLoading || withdrawalLoadingMore}
            onExpand={withdrawalHasMore ? () => void loadMoreWithdrawals() : withdrawalWindow.expand}
            onCollapse={withdrawalWindow.collapse}
            className="mt-3"
          />
        </> : null}
      </AdminListShell>

      <Modal
        surface="admin-withdraw-decision"
        open={decisionOpen && selected !== null && pending === null}
        onClose={closeDecision}
        closeDisabled={payingId === selected?.id}
        title={selected ? `Заявка #${selected.id}` : "Заявка на выплату"}
      >
        {selected ? (
          <div className={`grid gap-3 ${styles.decision}`} data-withdraw-decision-modal="withdraw-decision">
            {([
              ["Global ID", adminGlobalIdValue(selected.global_id)],
              ["Сумма к оплате", `${formatD8ToHuman(selected.amount_efhc)} EFHCm`],
            ] as const).map(([label, value]) => (
              <label key={label} className="grid gap-1">
                <span className="text-xs efhc-text-muted">{label}</span>
                <input className="efhc-input w-full" readOnly value={value} />
              </label>
            ))}
            <label className="grid gap-1">
              <span className="text-xs efhc-text-muted">Адрес получателя</span>
              <textarea className="efhc-input w-full" rows={2} readOnly value={publicRecipientAddress(selected.external_address || "") || "—"} />
            </label>
            <label className="grid gap-1">
              <span className="text-xs efhc-text-muted">Средство выплаты</span>
              <input className="efhc-input w-full" readOnly value={selected.payout_asset || "—"} />
            </label>
            {String(selected.status).toUpperCase() === "PENDING" && (selected.payout_pending_confirmation || serverReservedIds[String(selected.id)]) ? <p role="status">Ожидает подтверждения</p> : null}
            {error ? <p role="alert" data-admin-feedback="error">{error}</p> : null}
            {walletRouteNotice ? <p role="status" data-admin-feedback="notice">{walletRouteNotice}</p> : null}
            <div className="grid gap-2" data-withdraw-primary-actions="primary-actions">
              <Button
                onClick={() => void payWithWallet(selected)}
                disabled={String(selected.status).toUpperCase() !== "PENDING" || loading || payingId !== null || Boolean(pendingWalletPayout.current) || selected.payout_pending_confirmation || Boolean(serverReservedIds[String(selected.id)])}
              >
                {payingId === selected.id ? "Оплата…" : "Оплатить"}
              </Button>
              <Button
                variant="secondary"
                onClick={() => openReject(selected)}
                disabled={String(selected.status).toUpperCase() !== "PENDING" || loading || payingId !== null || Boolean(pendingWalletPayout.current) || selected.payout_pending_confirmation || Boolean(walletPayoutAttemptFor(selected.id)) || Boolean(serverReservedIds[String(selected.id)])}
              >
                Отказать
              </Button>
            </div>

          </div>
        ) : null}
      </Modal>

      <AdminPromptModal
        dataAdminPromptMarker="withdrawal-reject"
        open={pending !== null}
        title="Подтвердить отказ"
        submitLabel="Подтвердить отказ"
        fields={[
          { key: "summary", label: "Контекст", type: "textarea", readOnly: true },
          {
            key: "reason",
            label: t("admin.reject_reason_prompt"),
            type: "textarea",
            readOnly: true,
          },
        ]}
        values={{
          summary: selectedSummary,
          reason: WITHDRAW_REJECTION_COMMENT,
        }}
        onChange={() => {}}
        onClose={() => setPending(null)}
        onSubmit={() => {
          void submitAction();
        }}
        busy={loading}
        feedback={error}
      />
    </AdminPage>
  );
}
