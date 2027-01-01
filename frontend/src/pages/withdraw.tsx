import { publicRecipientAddress } from "../lib/ton/publicRecipientAddress";
import { fitMetricLabel } from "../components/ui/fitMetricLabel";
import { fitPortfolioText } from "../components/ui/fitPortfolioText";
import { LoadingIndicator } from "../components/ui/LoadingIndicator";
import { showReadLoading, showUnconfirmedReadLoading } from "../lib/readLoadingPresentation";
import React, { useContext, useEffect, useMemo, useRef, useState } from "react";
import {useOwnerDraft} from "../hooks/useOwnerDraft";
import { LayoutContext } from "../components/Layout";
import { DownloadLabel } from "../components/ui/DownloadLabel";
import { Button } from "../components/ui/Button";
import { FieldFeedback } from "../components/ui/FieldFeedback";
import { Card } from "../components/ui/Card";
import { WithdrawRequestFilter } from "../components/WithdrawRequestFilter";
import type { SyncSnapshot } from "../hooks/useSnapshot";
import { useProfileWallets } from "../queries/useProfile";
import { publicApiErrorMessage } from "../lib/publicError";
import { cmp8, format8, formatD8ToHuman } from "../lib/format";
import { useTestTelegramConfirmation } from "../hooks/useTestTelegramConfirmation";
import { newIdempotencyKey } from "../lib/idempotency";
import { hapticMedium, onTelegramViewportChanged } from "../lib/telegram";
import { useAuthOwnerGlobalId } from "../auth/AuthSessionProvider";
import { useT } from "../hooks/useT";
import { useInterfaceVariantSurface } from "../hooks/useInterfaceVariantSurface";
import { GameHero, GamePageShell } from "../components/ui/GameShell";
import { withdrawStatusLabel } from "../lib/humanLabels";
import {
  useCancelWithdrawRequest,
  useCreateWithdrawRequest,
  useWithdrawalsPage,
} from "../queries/useWithdrawals";
import type { DbId } from "../types/db-id";
import { useProfileHistoryExport } from "../queries/useProfile";

// Guard marker: Latest withdraw outcome

function formatDate(value: string, locale: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString(locale);
}

function isValidD8(raw: string): boolean {
  const value = raw.trim();
  if (!value) return false;
  if (value.includes("e") || value.includes("E")) return false;
  if (value.includes("-")) return false;
  // A trailing decimal separator is an unfinished draft, not a parsable D8 amount.
  return /^\d+(?:\.\d{1,8})?$/.test(value);
}

export default function WithdrawPage(props: {
  snap: SyncSnapshot | null;
}) {
  const t = useT();
  const globalId = useAuthOwnerGlobalId();
  // An incomplete/stale financial read must never unmount this static page.
  // Invalid precision remains unusable for a withdrawal, not coerced to funds.
  const mainBalance = useMemo(() => {
    try {
      return format8(props.snap?.profile?.main_balance ?? "0");
    } catch {
      return null;
    }
  }, [props.snap?.profile?.main_balance]);
  const mainBalanceHuman = mainBalance === null ? "—" : formatD8ToHuman(mainBalance);
  const walletsMe = useProfileWallets();
  // A pending/failed server query is not evidence that a wallet must be linked.
  const walletBindingReady = Boolean(walletsMe.data && !walletsMe.isError);
  const { confirm, openWalletConnect, openWalletLogin, settings, toast, lang } =
    useContext(LayoutContext);
  const withdrawSurface = useInterfaceVariantSurface<HTMLDivElement>("WD", {
    dotsPlacement: "below",
  });
  const [amount, setAmount] = useOwnerDraft("withdraw.amount", mainBalance ?? "");
  const amountRevision = useRef(0);
  const createAttempt = useRef<{ owner: typeof globalId; revision: number; walletId: DbId } | null>(null);
  const amountInputRef = useRef<HTMLInputElement | null>(null);
  const createSurfaceRef = useRef<HTMLDivElement | null>(null);
  const [statusFilter, setStatusFilter] = useState("all");
  const historyExport = useProfileHistoryExport((nextFreeAt) => confirm(
    "journal-export", t("history.export_payment_title"),
    t("history.export_payment_detail").replace("{date}", new Date(nextFreeAt).toLocaleString(lang)),
    t("history.export_pay"),
  ));
  const historyExporting = historyExport.isPending;
  const withdrawalsQ = useWithdrawalsPage({ statusFilter: "all" });
  const items = useMemo(() => {
    const pages = withdrawalsQ.data?.pages;
    return (Array.isArray(pages)
      ? pages.flatMap((page) => Array.isArray(page?.items) ? page.items : [])
      : []
    ).filter((item) => item.status !== "CANCELED" && (statusFilter === "all" || item.status === statusFilter));
  }, [withdrawalsQ.data, statusFilter]);

  useEffect(() => {
    let frameOne = 0;
    let frameTwo = 0;

    const recoverFocusedAmount = () => {
      const input = amountInputRef.current;
      if (!input || document.activeElement !== input) return;

      if (frameOne) window.cancelAnimationFrame(frameOne);
      if (frameTwo) window.cancelAnimationFrame(frameTwo);

      frameOne = window.requestAnimationFrame(() => {
        frameTwo = window.requestAnimationFrame(() => {
          if (document.activeElement !== input) return;

          const main = input.closest<HTMLElement>(".efhc-game-shell_main");
          const action = createSurfaceRef.current?.querySelector<HTMLElement>(
            '[data-withdraw-action="create"]',
          );
          if (!main || !action) return;

          const mainRect = main.getBoundingClientRect();
          const nav = document.querySelector<HTMLElement>(".efhc-game-nav");
          const navTop = nav?.getBoundingClientRect().top ?? mainRect.bottom;
          const visibleTop = mainRect.top + 12;
          const visibleBottom = Math.min(mainRect.bottom, navTop) - 12;
          const inputRect = input.getBoundingClientRect();
          const actionRect = action.getBoundingClientRect();

          let delta = 0;
          if (actionRect.bottom > visibleBottom) {
            delta = actionRect.bottom - visibleBottom;
          }

          const inputTopAfterScroll = inputRect.top - delta;
          if (inputTopAfterScroll < visibleTop) {
            delta -= visibleTop - inputTopAfterScroll;
          }

          if (Math.abs(delta) > 0.5) {
            main.scrollTop += delta;
          }
        });
      });
    };

    const offTelegramViewport = onTelegramViewportChanged(recoverFocusedAmount);
    window.visualViewport?.addEventListener?.("resize", recoverFocusedAmount);

    return () => {
      offTelegramViewport();
      window.visualViewport?.removeEventListener?.("resize", recoverFocusedAmount);
      if (frameOne) window.cancelAnimationFrame(frameOne);
      if (frameTwo) window.cancelAnimationFrame(frameTwo);
    };
  }, []);

  const createWithdrawMutation = useCreateWithdrawRequest();
  const cancelWithdrawMutation = useCancelWithdrawRequest();
  const loading = showReadLoading(withdrawalsQ);
  const loadMoreError = withdrawalsQ.isFetchNextPageError && withdrawalsQ.error
    ? publicApiErrorMessage(withdrawalsQ.error, t)
    : null;
  const historyError = withdrawalsQ.error && !withdrawalsQ.isFetchNextPageError
    ? publicApiErrorMessage(withdrawalsQ.error, t)
    : null;
  const cancelError = cancelWithdrawMutation.error
    ? publicApiErrorMessage(cancelWithdrawMutation.error, t)
    : null;
  const pages = withdrawalsQ.data?.pages;
  // Older Android WebView engines do not implement Array.prototype.at.
  const lastPage = Array.isArray(pages) && pages.length
    ? pages[pages.length - 1]
    : undefined;
  const cursor = withdrawalsQ.hasNextPage
    ? lastPage?.next_cursor || null
    : null;
  const createBusy = createWithdrawMutation.isPending;
  const cancelBusyId = cancelWithdrawMutation.isPending
    ? cancelWithdrawMutation.variables?.requestId || null
    : null;


  const withdrawMinOk = useMemo(
    () => mainBalance !== null && cmp8(mainBalance, "10.00000000") >= 0,
    [mainBalance],
  );
  const amountIssue = useMemo(() => {
    if (!amount.trim()) return "missing";
    if (!isValidD8(amount)) return "invalid";
    const value = format8(amount);
    if (cmp8(value, "10.00000000") < 0) return "minimum";
    if (mainBalance === null || cmp8(value, mainBalance) > 0) return "balance";
    return null;
  }, [amount, mainBalance]);
  const withdrawAmountOk = amountIssue === null;
  const showAmountIssue = amountIssue !== null && amountIssue !== "missing";
  const minHint = t("withdraw.min_hint");
  const invalidHint = t("withdraw.amount_invalid_range");
  const balanceHint = t("withdraw.amount_exceeds_balance");
  const unknownBalanceHint = t("withdraw.balance_unknown");
  const balanceKnown = props.snap?.profile?.main_balance != null && mainBalance !== null;
  const fieldError = !showAmountIssue ? null
    : amountIssue === "balance" ? (balanceKnown ? balanceHint : unknownBalanceHint)
    : amountIssue === "minimum" ? minHint
    : invalidHint;

  const activeWallets = useMemo(
    () => (walletsMe.data?.wallets || []).filter((wallet) => wallet.is_active && wallet.proof_verified === true),
    [walletsMe.data?.wallets],
  );
  const primaryWallet = useMemo(
    () => activeWallets.find((wallet) => wallet.is_primary) || null,
    [activeWallets],
  );

  const attempt = createAttempt.current;
  const createError = createWithdrawMutation.error && attempt && attempt.owner === globalId &&
    attempt.revision === amountRevision.current && attempt.walletId === primaryWallet?.id
    ? publicApiErrorMessage(createWithdrawMutation.error, t)
    : null;
  // Reserve space for all public operation errors before displaying any of them.
  const createErrorMessages = [
    "common.session_expired", "common.action_not_available_now", "common.not_found",
    "common.try_later", "common.service_temporarily_unavailable", "common.load_error",
    "error.fallback_auth", "error.fallback_permission", "error.fallback_not_found",
    "error.fallback_conflict", "error.fallback_server", "error.fallback_validation",
  ].map(key => t(key));

  const statusLabel = (status: string): string =>
    withdrawStatusLabel(status, t);

  const requestTitle = (id: DbId): string =>
    t("withdraw.request_number").replace("{id}", String(id));

  async function exportWithdrawRequests(format: "csv" | "xlsx") {
    if (historyExporting) return;
    try {
      await historyExport.mutateAsync({ format, category: "withdraw" });
    } catch (error) {
      toast(publicApiErrorMessage(error, t, "withdraw.export_error"), "error");
    }
  }


  const withConfirmation = useTestTelegramConfirmation(globalId, {
    amount, withdrawAmountOk, withdrawMinOk, primaryWallet, pendingRequests: items,
  }, true);

  async function createWithdraw() {
    if (!globalId) return;
    if (!primaryWallet) {
      if (!walletBindingReady) return;
      openWalletConnect();
      return;
    }
    if (!withdrawAmountOk || !withdrawMinOk) return;
    const wallet = primaryWallet;
    const amountInput = amountInputRef.current;
    const revision = amountRevision.current;
    await withConfirmation(
      () => confirm("withdraw", t("withdraw.confirm_create_title"), t("withdraw.confirm_create_detail"), t("withdraw.create_request"), "withdraw-create"),
      (latest) => latest.amount === amount && latest.withdrawAmountOk && latest.withdrawMinOk &&
        revision === amountRevision.current && amountInput !== null && amountInputRef.current === amountInput && amountInput.value === amount &&
        latest.primaryWallet?.id === wallet.id && latest.primaryWallet.wallet_address === wallet.wallet_address,
      async (beforeSend, sameActor) => {
        if (beforeSend && !beforeSend()) return;

        try {
          createAttempt.current = { owner: globalId, revision, walletId: wallet.id };
          await createWithdrawMutation.mutateAsync({
            amount: format8(amount),
            walletId: wallet.id,
            beforeSend,
            idempotencyKey: newIdempotencyKey(),
          });
          if (!sameActor || sameActor()) toast(t("withdraw.request_accepted"), "success");
        } catch {
          // The mutation error is rendered through the safe public error helper.
        }
      },
    );
  }

  async function cancelWithdraw(requestId: DbId) {
    await withConfirmation(
      () => confirm("withdraw", t("withdraw.confirm_cancel_title"), t("withdraw.confirm_cancel_detail"), t("withdraw.cancel_request")),
      (latest) => latest.pendingRequests.some((item) => item.id === requestId && item.status === "PENDING" && !item.cancel_requested),
      async (beforeSend, sameActor) => {
        try {
          const result = await cancelWithdrawMutation.mutateAsync({
            requestId,
            beforeSend,
            idempotencyKey: newIdempotencyKey(),
          });
          if (!sameActor || sameActor()) {
            if (result.status === "CANCELED") toast(t("withdraw.toast_canceled"), "success");
            else if (result.cancel_requested) toast(t("withdraw.cancel_verifying"), "info");
            else toast(statusLabel(result.status), "info");
          }
        } catch {
          // The mutation error is rendered through the safe public error helper.
        }
      },
    );
  }



  return (
    <GamePageShell
      ref={withdrawSurface.ref}
      {...withdrawSurface.handlers}
      className="efhc-withdraw-trust-shell efhc-withdraw-shell"
      data-wd={withdrawSurface.variant}
      data-public-visual-trust="hub-browser-shop-withdraw-ads"
      data-public-surface="withdraw"
      data-withdraw-runtime="react-query-create-cancel-history"
      data-withdraw-layout="exchange-family-v278"
      data-withdraw-stats-layout="exchange-list-v282"
    >
      <GameHero
        className="efhc-withdraw-hero"
        kicker={t("withdraw.standalone_kicker")}
        title={t("withdraw.title")}
      >
        <div className="efhc-withdraw-summary-list" data-withdraw-summary-layout="stacked-list-v282">
          <div className="efhc-withdraw-summary-row">
            <span ref={fitMetricLabel} className="efhc-withdraw-summary-label">{t("withdraw.available_to_withdraw")}</span>
            <strong className="efhc-withdraw-summary-value efhc-financial-number">
              <span ref={fitPortfolioText} data-withdraw-fit-value><span data-portfolio-fit-text>{mainBalanceHuman} EFHCm</span></span>
            </strong>
          </div>
          <div className="efhc-withdraw-summary-row">
            <span ref={fitMetricLabel} className="efhc-withdraw-summary-label">{t("wallet.primary_wallet")}</span>
            <strong className="efhc-withdraw-summary-value" style={{ whiteSpace: "normal", overflowWrap: "anywhere" }}>
              {primaryWallet ? publicRecipientAddress(primaryWallet.wallet_address) || "—" : !globalId || walletBindingReady ? t("withdraw.not_connected") : t(walletsMe.isError ? "wallet.error_body" : "wallet.loading_wallets_body")}
            </strong>
          </div>
        </div>
      </GameHero>

      <Card
        title={t("withdraw.new_request")}
        className="efhc-withdraw-create-card efhc-withdraw-action-card"
        data-withdraw-create-dialog="exchange-family-v278"
      >
        <div ref={createSurfaceRef} className="efhc-exchange-panel efhc-withdraw-create-card_body">
          <div className="efhc-exchange-action-surface">
          <div className="efhc-exchange-canonical-row">
            <div>
              <div className="text-xs efhc-text-muted2" ref={fitMetricLabel}>
                {t("withdraw.available_to_withdraw")}
              </div>
              <div className="mt-1 font-semibold tabular-nums efhc-financial-number">
                <span ref={fitPortfolioText} data-withdraw-fit-value><span data-portfolio-fit-text>{mainBalanceHuman} EFHCm</span></span>
              </div>
            </div>
            <Button
              variant="secondary"
              className="efhc-withdraw-max-cta"
              data-efhc-canon-max="true"
              onClick={() => {
                hapticMedium(settings.haptics_enabled);
                if (mainBalance !== null) {
                  amountRevision.current++;
                  setAmount(mainBalance);
                }
              }}
            >
              {t("withdraw.max")}
            </Button>
          </div>

          <label className="efhc-exchange-input-group">
            <span className="text-xs efhc-text-muted2">
              {t("withdraw.efhc_amount")}
            </span>
            <input
              ref={amountInputRef}
              value={amount}
              onChange={(e) => { amountRevision.current++; setAmount(e.target.value); }}
              className="efhc-input mt-2 w-full tabular-nums"
              data-amount-state={showAmountIssue ? "invalid" : "valid"}
              inputMode="decimal"
              aria-invalid={showAmountIssue}
              aria-describedby="efhc-withdraw-amount-helper"
              data-withdraw-amount-input="efhcm-main-only"
            />
          </label>

          <FieldFeedback id="efhc-withdraw-amount-helper" hint={minHint} error={fieldError || createError}
            messages={[invalidHint, balanceHint, unknownBalanceHint, ...createErrorMessages]} />

          {!primaryWallet ? (
             <Button variant="secondary" className="w-full" data-withdraw-action="connect-wallet" disabled={Boolean(globalId) && !walletBindingReady} onClick={() => {
               // Guests sign in through the existing TON account proof flow; authenticated users link only after binding truth is known.
               if (!globalId) { openWalletLogin(); return; }
               if (walletBindingReady) openWalletConnect();
             }}>
               {t("withdraw.connect_wallet")}
             </Button>
           ) : null}

          <Button
            className="mt-3 w-full"
            data-withdraw-action="create"
            data-withdraw-ad-gate="required-zero-reward"
            onClick={() => void createWithdraw()}
            disabled={
              createBusy ||
              !primaryWallet ||
              !withdrawAmountOk ||
              !withdrawMinOk
            }
          >
            {createBusy ? t("withdraw.creating") : t("withdraw.create_request")}
          </Button>
          </div>
        </div>
      </Card>

      <Card className="efhc-withdraw-requests-history">
        <WithdrawRequestFilter
          title={t("withdraw.my_requests")}
          label={t("withdraw.filter_label")}
          selected={statusFilter}
          onChange={setStatusFilter}
          reduceMotion={settings.reduce_motion}
          options={[
            ["all", t("withdraw.filter_all")],
            ["PENDING", t("withdraw.status_pending")],
            ["PAID", t("withdraw.status_paid")],
            ["REJECTED", t("withdraw.status_rejected")],
          ]}
        />
        <div className="space-y-3">

          {historyError ? <div className="text-sm efhc-withdraw-inline-alert" role="alert" data-withdraw-history-error="true">{historyError}</div> : null}
          {cancelError ? <div className="text-sm efhc-withdraw-inline-alert" role="alert">{cancelError}</div> : null}
          {loading ? (
            <LoadingIndicator label={t("withdraw.loading_requests")} />
          ) : null}
          {!showUnconfirmedReadLoading(withdrawalsQ) && !historyError && items.length === 0 && !withdrawalsQ.hasNextPage ? (
            <p className="text-sm font-normal" role="status" data-withdraw-empty-text="true">{t("withdraw.no_requests_yet")}</p>
          ) : null}

          {items.length > 0 ? <div className="efhc-history-bank-feed" data-withdraw-requests-layout="history-style">
            <div className="efhc-history-bank-operation-list" role="list">
              {items.map((item) => {
                const cancellationPending = item.status === "PENDING" && item.cancel_requested === true;
                const status = cancellationPending ? t("withdraw.cancel_verifying") : statusLabel(item.status);
                const statusKind = item.status === "PAID"
                  ? "done"
                  : item.status === "PENDING"
                    ? "pending"
                    : "failed";
                return (
                  <details
                    key={item.id}
                    className="efhc-history-bank-operation efhc-withdraw-request-history-item"
                    data-status-kind={statusKind}
                    data-withdraw-request-id={String(item.id)}
                  >
                    <summary className="efhc-history-bank-operation-summary">
                      <span className="efhc-history-bank-operation-icon" aria-hidden="true">−</span>
                      <span className="efhc-history-bank-operation-copy">
                        <strong>{requestTitle(item.id)}</strong>
                        <time dateTime={item.created_at}>{formatDate(item.created_at, lang)}</time>
                        <span>{status}</span>
                      </span>
                      <span className="efhc-history-bank-operation-value">
                        <strong className="efhc-financial-number">−{item.amount}</strong>
                        <small>EFHCm</small>
                        <em data-status-kind={statusKind}>{status}</em>
                      </span>
                    </summary>
                    <div className="efhc-history-bank-operation-details">
                      <div className="efhc-history-bank-operation-details-title">
                        {t("history.details_title")}
                      </div>
                      <div className="efhc-history-bank-operation-detail">
                        <span>{t("withdraw.created_at")}</span>
                        <strong>{formatDate(item.created_at, lang)}</strong>
                      </div>
                      <div className="efhc-history-bank-operation-detail">
                        <span>{t("withdraw.updated_at")}</span>
                        <strong>{formatDate(item.updated_at, lang)}</strong>
                      </div>
                      {item.status === "PENDING" && !cancellationPending ? (
                        <div className="efhc-withdraw-request-inline-action">
                          <Button
                            variant="secondary"
                            disabled={cancelBusyId === item.id}
                            data-withdraw-action="cancel"
                            data-withdraw-cancel-id={item.id}
                            onClick={() => void cancelWithdraw(item.id)}
                          >
                            {cancelBusyId === item.id
                              ? t("withdraw.canceling")
                              : t("withdraw.cancel_request")}
                          </Button>
                        </div>
                      ) : null}
                    </div>
                  </details>
                );
              })}
            </div>
          </div> : null}

          {loadMoreError ? (
            <div
              className="text-sm efhc-withdraw-inline-alert"
              role="alert"
              data-withdraw-load-more-error="true"
            >
              {loadMoreError}
            </div>
          ) : null}

          {cursor ? (
            <div className="efhc-withdraw-requests-actions">
              <Button
                variant="secondary"
                disabled={withdrawalsQ.isFetchingNextPage}
                data-withdraw-action="load-more"
                aria-busy={withdrawalsQ.isFetchingNextPage}
                onClick={() => void withdrawalsQ.fetchNextPage()}
              >
                {withdrawalsQ.isFetchingNextPage
                  ? t("common.loading")
                  : t("common.load_more")}
              </Button>
            </div>
          ) : null}
        </div>
      </Card>

      <Card
        title={t("history.export_title")}
        className="efhc-withdraw-export-card"
        data-withdraw-history-export="withdraw-requests-csv-xlsx"
      >
        <span className="sr-only" role="status">{historyExporting ? t("history.exporting") : ""}</span>
        <div className="efhc-withdraw-history-export-actions">
          <Button
            variant="secondary"
            disabled={historyExporting}
            data-history-export="csv-server-side"
            aria-label={t("history.export_csv")}
            title={t("history.export_csv")}
            aria-busy={Boolean(historyExporting)}
            onClick={() => void exportWithdrawRequests("csv")}
          >
            <DownloadLabel format="CSV" />
          </Button>
          <Button
            variant="secondary"
            disabled={historyExporting}
            data-history-export="xlsx-server-side"
            aria-label={t("history.export_xlsx")}
            title={t("history.export_xlsx")}
            aria-busy={Boolean(historyExporting)}
            onClick={() => void exportWithdrawRequests("xlsx")}
          >
            <DownloadLabel format="XLSX" />
          </Button>
        </div>
      </Card>
    </GamePageShell>
  );
}
