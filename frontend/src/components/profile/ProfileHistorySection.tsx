import React, { useContext, useMemo } from "react";
import { useRouter } from "next/router";
import { useT } from "../../hooks/useT";
import { LayoutContext } from "../Layout";
import { DownloadLabel } from "../ui/DownloadLabel";
import { Button } from "../ui/Button";
import { BalanceSummaryCard } from "./history/BalanceSummaryCard";
import { BalanceHistoryEmptyState } from "./history/BalanceHistoryEmptyState";
import { BalanceHistoryLoadMore } from "./history/BalanceHistoryLoadMore";
import {
  HistoryOperationFeed,
  type HistoryOperationModel,
} from "./history/HistoryOperationFeed";
import { useInterfaceVariantSurface } from "../../hooks/useInterfaceVariantSurface";
import { useInterfaceCustomization } from "../../hooks/useInterfaceCustomization";
import { VariantIndicatorDots } from "../interface-settings/InterfaceIndicators";
import {
  balanceTypeLabel,
  historyOperationKindLabel,
  historySourceLabel,
  historyStatusLabel,
} from "../../lib/humanLabels";
import type { ProfileHistoryItem } from "../../services/profile.service";

export type HistoryFilter =
  | "all"
  | "purchases"
  | "exchange"
  | "withdraw"
  | "bonuses"
  | "panels";

type Props = {
  appearance?: "balance-page";
  totalBalance: string;
  mainBalance: string;
  bonusBalance: string;
  items: ProfileHistoryItem[];
  loading: boolean;
  error: string | null;
  nextCursor: string | null;
  activeFilter: string;
  onFilterChange: (filter: HistoryFilter) => void;
  onRefresh: () => void;
  onLoadMore: () => void;
  onExportCsv?: () => void;
  onExportXlsx?: () => void;
  withdrawHref?: "/withdraw";
  exporting?: boolean;
  reasonLabel: (reason: string) => string;
};

const FILTERS: HistoryFilter[] = [
  "all",
  "purchases",
  "exchange",
  "withdraw",
  "bonuses",
  "panels",
];

export function normalizeHistoryFilter(value: string): HistoryFilter {
  return FILTERS.includes(value as HistoryFilter)
    ? (value as HistoryFilter)
    : "all";
}

function filterLabelKey(filter: HistoryFilter): string {
  return `history.filter_${filter}`;
}

function pageHintKey(filter: HistoryFilter): string {
  return `history.page_${filter}_hint`;
}

function categoryForItem(item: ProfileHistoryItem): HistoryFilter | "other" {
  const reason = String(item.reason || "").toLowerCase();
  if (item.kind === "exchange" || reason.includes("exchange")) return "exchange";
  if (item.source === "withdraw_request" || reason.includes("withdraw")) return "withdraw";
  if (reason.includes("panel")) return "panels";
  if (
    item.balance_type === "bonus"
    || reason.includes("bonus")
    || reason.includes("referral")
    || reason.includes("task")
    || reason.includes("ad_")
  ) return "bonuses";
  if (
    item.source === "shop_order"
    || item.source === "payment_intent"
    || reason.includes("shop")
    || reason.includes("payment")
    || reason.includes("deposit")
    || reason.includes("purchase")
  ) return "purchases";
  return "other";
}

function statusKind(status: string | null): HistoryOperationModel["statusKind"] {
  const value = String(status || "completed").toLowerCase();
  if (["paid", "confirmed", "completed", "done", "success", "approved", "paid_auto"].includes(value)) return "done";
  if (["rejected", "failed", "error", "canceled", "cancelled", "expired"].includes(value)) return "failed";
  if (["pending", "processing", "confirming", "network_processing", "retrying", "external_detected", "paid_pending_manual"].includes(value)) return "pending";
  return "neutral";
}

function dateTimeDetail(value: string, locale: string, includeSeconds: boolean): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString(locale, {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    ...(includeSeconds ? { second: "2-digit" } : {}),
  });
}

function executionDateForBalance(item: ProfileHistoryItem): string | null {
  const isWithdrawal = item.source === "withdraw_request";
  if (isWithdrawal && String(item.status ?? "").toLowerCase() !== "paid") return null;
  // Existing ledger timestamps are set when the entry is posted, not when a
  // request is created. Never use a request timestamp for a withdrawal.
  const value = item.executed_at === undefined && item.source === "ledger"
    ? item.occurred_at
    : item.executed_at;
  return value && Number.isFinite(new Date(value).getTime()) ? value : null;
}

function presentHistoryOperation(
  item: ProfileHistoryItem,
  lang: string,
  t: ReturnType<typeof useT>,
  reasonLabel: Props["reasonLabel"],
): HistoryOperationModel {
  const status = historyStatusLabel(item.status || "completed", t);
  const actualAmount = item.amount_efhc || item.amount_asset;
  const asset = item.asset === "TON" ? "GRAM" : item.asset || (item.balance_type === "bonus" ? "EFHCb" : "EFHCm");
  const direction = item.direction === "credit" || item.direction === "debit"
    ? item.direction
    : "neutral";
  const isWithdrawal = item.source === "withdraw_request";
  // Keep legacy ledger exchanges on the same template as the Exchange filter.
  const isExchange = item.source === "ledger" && categoryForItem(item) === "exchange";
  const isLedger = item.source === "ledger" && item.kind === "balance_transfer" && !isExchange;
  const knownTemplate = isWithdrawal || isExchange || isLedger;
  const executionAt = executionDateForBalance(item);
  const details: HistoryOperationModel["details"] = [
    { label: t("history.detail_operation_id"), value: `#${item.id}` },
    ...(executionAt ? [{ label: t("history.detail_date"), value: dateTimeDetail(executionAt, lang, !knownTemplate) }] : []),
    { label: t("history.detail_status"), value: status },
  ];
  const balance = item.balance_type ? balanceTypeLabel(item.balance_type, t) : null;
  const movement = direction === "neutral" ? null : t(`history.${direction}`);
  const amountWithAsset = actualAmount && item.asset ? `${actualAmount} ${asset}` : null;
  let subtitle = `${historySourceLabel(item.source, t)} · ${status}`;

  if (isWithdrawal) {
    subtitle = `#${item.id} · ${status}`;
    if (amountWithAsset) details.push({ label: t("history.detail_amount"), value: amountWithAsset });
  } else if (isExchange) {
    // The unified feed only supplies the received EFHC for historical exchanges.
    // Show the fixed canonical rate; do not reconstruct the spent kWh.
    const received = item.amount_efhc && item.asset ? `${item.amount_efhc} ${asset}` : null;
    if (received) {
      subtitle = `${t("history.detail_received")}: ${received}`;
      details.push({ label: t("history.detail_received"), value: received });
    }
    details.push({ label: t("history.detail_rate"), value: "1 kWh = 1 EFHCm" });
  } else if (isLedger) {
    const panelPublicId = item.panel_public_id;
    if (direction === "debit" && item.reason === "panel_activation"
      && panelPublicId && /^PNL-(?!00000000)[0-9]{8}$/.test(panelPublicId)) {
      details.push({ label: t("panels.panel_id"), value: panelPublicId.replace("-", "") });
    }
    if (balance && movement) subtitle = `${balance} · ${movement}`;
    if (balance) details.push({ label: t("history.detail_balance"), value: balance });
    if (movement) details.push({ label: t("history.detail_type"), value: movement });
  } else {
    details.push({ label: t("history.detail_type"), value: historyOperationKindLabel(item.kind, t) });
    if (balance) details.push({ label: t("history.detail_balance"), value: balance });
  }

  return {
    key: `${item.source}:${item.id}`,
    title: isWithdrawal ? t("history.reason.withdraw") : reasonLabel(item.reason || item.kind),
    subtitle,
    createdAt: item.occurred_at,
    executionAt,
    amount: actualAmount || "0",
    asset,
    tone: isWithdrawal ? "neutral" : direction,
    status,
    statusKind: statusKind(item.status),
    details,
  };
}

export function ProfileHistorySection(props: Props) {
  const router = useRouter();
  const t = useT();
  const { lang } = useContext(LayoutContext);
  const isReferenceBalance = props.appearance === "balance-page";
  const { effective } = useInterfaceCustomization();
  const historySurface = useInterfaceVariantSurface<HTMLDivElement>("HI", {
    dotsPlacement: "below",
    registerDots: !isReferenceBalance,
  });
  const variant = historySurface.variant;
  const activeFilter = normalizeHistoryFilter(props.activeFilter);

  const visibleItems = useMemo(() => props.items.filter((item) =>
    item.source !== "withdraw_request" || item.status !== "CANCELED"), [props.items]);
  const operations = useMemo<HistoryOperationModel[]>(() => (
    visibleItems
      .filter((item) => activeFilter === "all" || categoryForItem(item) === activeFilter)
      .map((item) => {
        if (isReferenceBalance) return presentHistoryOperation(item, lang, t, props.reasonLabel);
        const status = historyStatusLabel(item.status || "completed", t);
        const reason = item.reason || item.kind;
        const sourceLabel = historySourceLabel(item.source, t);
        const kindLabel = historyOperationKindLabel(item.kind, t);
        const title = item.source === "withdraw_request"
          ? t("history.reason.withdraw")
          : props.reasonLabel(reason);
        const amount = item.amount_efhc || item.amount_asset || "0";
        const asset = item.asset || (item.balance_type === "bonus" ? "EFHCb" : "EFHCm");
        const direction = item.direction === "credit" || item.direction === "debit"
          ? item.direction
          : "neutral";
        const details = [
          { label: t("history.detail_operation_id"), value: `#${item.id}` },
          { label: t("history.detail_date"), value: dateTimeDetail(item.occurred_at, lang, true) },
          { label: t("history.detail_status"), value: status },
          { label: t("history.detail_type"), value: kindLabel },
        ];
        if (item.balance_type) {
          details.push({
            label: t("history.detail_balance"),
            value: balanceTypeLabel(item.balance_type, t),
          });
        }
        return {
          key: `${item.source}:${item.id}`,
          title,
          subtitle: `${sourceLabel} · ${status}`,
          createdAt: item.occurred_at,
          amount,
          asset,
          tone: direction,
          status,
          statusKind: statusKind(item.status),
          details,
        };
      })
  ), [activeFilter, isReferenceBalance, lang, visibleItems, props.reasonLabel, t]);

  const showReadError = Boolean(props.error) && !props.loading && visibleItems.length === 0;
  const showFilterEmpty = !props.error && !props.loading && visibleItems.length > 0 && operations.length === 0;
  const showEmptyFeed = isReferenceBalance && !props.loading && operations.length === 0;
  const layout = variant === "HI-04" || variant === "HI-07" ? "flat" : "grouped";

  const balances = (
    <div
      className="efhc-history-balance-stack"
      data-history-balances="total-main-bonus"
      data-history-block="balances"
    >
      <BalanceSummaryCard title={t("history.balance_total_asset")} value={props.totalBalance} tone="neutral" asset="EFHC" />
      <BalanceSummaryCard title={t("history.balance_main_asset")} value={props.mainBalance} tone="main" asset="EFHCm" />
      <BalanceSummaryCard title={t("history.balance_bonus_asset")} value={props.bonusBalance} tone="bonus" asset="EFHCb" />
    </div>
  );

  return (
    <div
      ref={historySurface.ref}
      {...historySurface.handlers}
      className={props.appearance === "balance-page"
        ? "efhc-history-financial-section efhc-history-bank-module space-y-4"
        : "efhc-history-financial-section efhc-history-bank-module efhc-history-trust-section space-y-4"}
      data-hi={variant}
      data-hi-family="global-theme"
      data-hi-ux="banking-operation-center"
      data-public-surface="history"
      data-history-layout="banking-operation-center"
      data-history-source="profile-history-unified-keyset-50"
      data-history-online-page-size={50}
      data-history-active-page={activeFilter}
    >
      <div className="efhc-history-balance-header" data-history-fixed-header="balances">
        {balances}
      </div>

      <div className="efhc-history-section-head" data-history-block="head">
        {isReferenceBalance && historySurface.active ? (
          <div
            className="efhc-interface-variant-dots"
            data-indicator-group="HI"
            data-indicator-placement="balance-history"
            aria-hidden="true"
          >
            <VariantIndicatorDots group="HI" effective={effective} />
          </div>
        ) : null}
        <h2>{t("history.operations_title")}</h2>
        <span className="sr-only" role="status">{props.exporting ? t("history.exporting") : ""}</span>
        <div className="efhc-history-head-actions">
          {props.onExportCsv ? (
            <Button variant="secondary" onClick={props.onExportCsv} disabled={Boolean(props.exporting)}
              data-history-export="csv-server-side"
              aria-label={t("history.export_csv")}
              title={t("history.export_csv")}
              aria-busy={Boolean(props.exporting)}
            >
              <DownloadLabel format="CSV" />
            </Button>
          ) : null}
          {props.onExportXlsx ? (
            <Button variant="secondary" onClick={props.onExportXlsx} disabled={Boolean(props.exporting)}
              data-history-export="xlsx-server-side"
              aria-label={t("history.export_xlsx")}
              title={t("history.export_xlsx")}
              aria-busy={Boolean(props.exporting)}
            >
              <DownloadLabel format="XLSX" />
            </Button>
          ) : null}
          <Button variant="secondary" onClick={props.onRefresh}>{t("common.refresh")}</Button>
          {props.withdrawHref ? (
            <Button variant="secondary" data-history-withdraw-shortcut="head-grid"
              onContextMenu={(event) => event.preventDefault()}
              style={{ userSelect: "none", WebkitUserSelect: "none", WebkitTouchCallout: "none" } as React.CSSProperties}
              onClick={() => { if (props.withdrawHref) void router.push(props.withdrawHref).catch(() => undefined); }}>
              {t("history.open_withdraw")}
            </Button>
          ) : null}
        </div>
      </div>

      <div className="efhc-history-bank-nav" data-history-block="filters">
        <div className="efhc-history-filter-row" data-history-filters="bank-pages" role="tablist" aria-label={t("history.navigation_label")}>
          {FILTERS.map((filter) => (
            <button
              key={filter}
              type="button"
              role="tab"
              aria-selected={activeFilter === filter}
              className={`efhc-history-filter ${activeFilter === filter ? "efhc-history-filter--active" : ""}`}
              data-history-filter={filter}
              onClick={() => props.onFilterChange(filter)}
            >
              {t(filterLabelKey(filter))}
            </button>
          ))}
        </div>
        <div className="efhc-history-bank-page-hint">{t(pageHintKey(activeFilter))}</div>
      </div>

      {props.error && visibleItems.length > 0 ? (
        <div className="efhc-history-bank-source-warning" role="status">
          {t("history.partial_data_warning")}
        </div>
      ) : null}

      {activeFilter === "withdraw" ? (
        <div className="efhc-history-bank-page-title">{t("history.withdraw_requests")}</div>
      ) : null}

      {showReadError ? (
        <div data-history-state="read-error">
          <BalanceHistoryEmptyState
            title={t("profile.error_history")}
            body={t("history.load_error")}
            actionLabel={t("common.refresh")}
            onAction={props.onRefresh}
          />
        </div>
      ) : showEmptyFeed ? (
        <div
          className="efhc-history-bank-feed"
          data-history-state={visibleItems.length ? "filter-empty" : "true-empty"}
          data-history-layout={layout === "flat" ? "flat-bank-feed" : "date-grouped-bank-feed"}
        >
          {props.nextCursor ? <BalanceHistoryLoadMore onLoadMore={props.onLoadMore} /> : null}
        </div>
      ) : showFilterEmpty ? (
        <div data-history-state="filter-empty">
          <BalanceHistoryEmptyState
            title={`${t(filterLabelKey(activeFilter))}: ${t("history.empty_title")}`}
            body={t(pageHintKey(activeFilter))}
          />
        </div>
      ) : (
        <HistoryOperationFeed
          items={operations}
          loading={props.loading}
          hasMore={Boolean(props.nextCursor)}
          onLoadMore={props.onLoadMore}
          layout={layout}
        />
      )}

    </div>
  );
}
