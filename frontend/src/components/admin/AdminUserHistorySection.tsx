import { displayCoinSymbol } from "../../lib/coinDisplay";
import React, { useContext, useMemo } from "react";
import Link from "next/link";
import { isDbId } from "../../types/db-id";
import { isGlobalId } from "../../types/identity";
import { useT } from "../../hooks/useT";
import { LayoutContext } from "../Layout";
import { Button } from "../ui/Button";
import { LoadingIndicator } from "../ui/LoadingIndicator";
import { TelegramEmptyState } from "../ui/telegram/TelegramEmptyState";
import { fitAdminLabel } from "./fitAdminLabel";
import { balanceTypeLabel, historyOperationKindLabel, historySourceLabel, historyStatusLabel } from "../../lib/humanLabels";
import type { ProfileHistoryItem } from "../../services/profile.service";

/* Admin-owned read-only transaction presentation. Same ledger data and reason
   mapping, fixed grouped layout; never registers USER template/editor state. */
type HistoryFilter =
  | "all"
  | "purchases"
  | "exchange"
  | "withdraw"
  | "bonuses"
  | "panels";

type Props = {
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
  reasonLabel: (reason: string) => string;
  investigationGlobalId?: string;
  awaitingUser?: boolean;
};

const FILTERS: HistoryFilter[] = [
  "all",
  "purchases",
  "exchange",
  "withdraw",
  "bonuses",
  "panels",
];

function normalizeHistoryFilter(value: string): HistoryFilter {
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


function statusKind(status: string | null): AdminHistoryOperationModel["statusKind"] {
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


export type AdminHistoryOperationTone = "credit" | "debit" | "neutral";

export type AdminHistoryOperationDetail = {
  label: string;
  value: string;
};

export type AdminHistoryOperationModel = {
  key: string;
  title: string;
  subtitle: string;
  createdAt: string;
  executionAt?: string | null;
  amount: string;
  asset: string;
  tone: AdminHistoryOperationTone;
  status: string;
  statusKind: "done" | "pending" | "failed" | "neutral";
  details: AdminHistoryOperationDetail[];
  withdrawalHref?: string;
};

type AdminFeedProps = {
  items: AdminHistoryOperationModel[];
  loading: boolean;
  hasMore: boolean;
  onLoadMore: () => void;
};

type DateGroup = {
  key: string;
  label: string | null;
  items: AdminHistoryOperationModel[];
};


function displayedTime(item: AdminHistoryOperationModel): string | null {
  return item.executionAt === undefined ? item.createdAt : item.executionAt;
}

function timeSortValue(item: AdminHistoryOperationModel): number {
  const value = displayedTime(item);
  return value ? (parseDate(value)?.getTime() ?? Number.NEGATIVE_INFINITY) : Number.NEGATIVE_INFINITY;
}

function parseDate(value: string): Date | null {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function dateKey(value: string): string {
  const parsed = parseDate(value);
  if (!parsed) return value;
  const year = parsed.getFullYear();
  const month = String(parsed.getMonth() + 1).padStart(2, "0");
  const day = String(parsed.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function dateLabel(value: string, locale: string): string {
  const parsed = parseDate(value);
  if (!parsed) return value;
  return parsed.toLocaleDateString(locale, {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
}

function dateTimeLabel(value: string, locale: string): string {
  const parsed = parseDate(value);
  if (!parsed) return value;
  return parsed.toLocaleString(locale, {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function amountPrefix(tone: AdminHistoryOperationTone): string {
  if (tone === "credit") return "+";
  if (tone === "debit") return "−";
  return "";
}

function OperationCard({ item, locale }: { item: AdminHistoryOperationModel; locale: string }) {
  const t = useT();
  const time = displayedTime(item);
  return (
    <details
      className="efhc-admin-history-bank-operation"
      data-operation-tone={item.tone}
      data-status-kind={item.statusKind}
    >
      <summary className="efhc-admin-history-bank-operation-summary">
        <span className="efhc-admin-history-bank-operation-icon" aria-hidden="true">
          {item.tone === "credit" ? "+" : item.tone === "debit" ? "−" : "•"}
        </span>
        <span className="efhc-admin-history-bank-operation-copy">
          <strong>{item.title}</strong>
          {time ? <time dateTime={time}>{dateTimeLabel(time, locale)}</time> : null}
          <span>{item.subtitle}</span>
        </span>
        <span className="efhc-admin-history-bank-operation-value">
          <strong ref={fitAdminLabel} className="efhc-financial-number">
            {amountPrefix(item.tone)}{item.amount}
          </strong>
          <small>{displayCoinSymbol(item.asset)}</small>
          <em data-status-kind={item.statusKind}>{item.status}</em>
        </span>
      </summary>
      <div className="efhc-admin-history-bank-operation-details">
        <div className="efhc-admin-history-bank-operation-details-title">
          {t("history.details_title")}
        </div>
        {item.details.map((detail, index) => (
          <div className="efhc-admin-history-bank-operation-detail" key={`${item.key}:${index}`}>
            <span>{detail.label}</span>
            <strong>{detail.value}</strong>
          </div>
        ))}
        {item.withdrawalHref ? <Link prefetch={false} href={item.withdrawalHref}>Открыть заявку на вывод</Link> : null}
      </div>
    </details>
  );
}


function AdminHistoryOperationFeed(props: AdminFeedProps) {
  const t = useT();
  const { lang } = useContext(LayoutContext);
  const sorted = useMemo(
    () => [...props.items].sort((a, b) => {
      const aTime = timeSortValue(a);
      const bTime = timeSortValue(b);
      return aTime === bTime ? 0 : bTime - aTime;
    }),
    [props.items],
  );
  const groups = useMemo<DateGroup[]>(() => {
    const ordered: DateGroup[] = [];
    const index = new Map<string, DateGroup>();
    for (const item of sorted) {
      const time = displayedTime(item);
      const key = time ? dateKey(time) : "undated";
      let group = index.get(key);
      if (!group) {
        group = { key, label: time ? dateLabel(time, lang) : null, items: [] };
        index.set(key, group);
        ordered.push(group);
      }
      group.items.push(item);
    }
    return ordered;
  }, [lang, sorted]);

  if (props.loading && sorted.length === 0) {
    return (
      <div data-history-state="loading"><LoadingIndicator label={t("history.loading_items")} /></div>
    );
  }
  if (!props.loading && sorted.length === 0) {
    return (
      <div data-history-state="true-empty">
        <TelegramEmptyState title={t("history.empty_title")} detail={t("history.empty_body")} />
      </div>
    );
  }

  return (
    <div
      className="efhc-admin-history-bank-feed"
      data-admin-history-layout="date-grouped"
    >
      {props.loading ? <LoadingIndicator label={t("history.loading_items")} /> : null}
      {groups.map((group) => (
        <section className="efhc-admin-history-bank-day" key={group.key} data-operation-date={group.label ? group.key : undefined}>
          {group.label ? <div className="efhc-admin-history-bank-day-title sr-only">{group.label}</div> : null}
          <div className="efhc-admin-history-bank-operation-list" role="list">
            {group.items.map((item) => <OperationCard key={item.key} item={item} locale={lang} />)}
          </div>
        </section>
      ))}
      {props.hasMore ? <Button variant="secondary" onClick={props.onLoadMore}>{t("common.load_more")}</Button> : null}
    </div>
  );
}

export function AdminBalanceSummaryRow(props: { title: string; value: string; tone: "neutral" | "main" | "bonus"; asset: "EFHC" | "EFHCm" | "EFHCb" }) {
  return <div className="efhc-admin-history-balance-row" data-balance-tone={props.tone} data-balance-asset={props.asset}>
    <span ref={fitAdminLabel}>{props.title}</span>
    <strong ref={fitAdminLabel} className="efhc-financial-number">{props.value}</strong>
  </div>;
}
export function AdminUserHistorySection(props: Props) {
  const t = useT();
  const { lang } = useContext(LayoutContext);
  const activeFilter = normalizeHistoryFilter(props.activeFilter);
  const operations = useMemo<AdminHistoryOperationModel[]>(() => (
    props.items
      .filter((item) => activeFilter === "all" || categoryForItem(item) === activeFilter)
      .map((item) => {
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
          withdrawalHref: item.source === "withdraw_request" && isGlobalId(props.investigationGlobalId) && isDbId(item.id)
            ? `/admin/withdrawals?${new URLSearchParams({ global_id: props.investigationGlobalId, request_id: item.id }).toString()}`
            : undefined,
        };
      })
  ), [activeFilter, lang, props.items, props.reasonLabel, props.investigationGlobalId, t]);


  const readError = Boolean(props.error) && !props.loading && props.items.length === 0;
  return <div className="efhc-admin-user-history" data-admin-user-history="fixed-grouped" data-history-active-page={activeFilter}>
    <div className="efhc-admin-history-balance-stack" data-history-balances="total-main-bonus">
      <AdminBalanceSummaryRow title={t("history.balance_total_asset")} value={props.totalBalance} tone="neutral" asset="EFHC" />
      <AdminBalanceSummaryRow title={t("history.balance_main_asset")} value={props.mainBalance} tone="main" asset="EFHCm" />
      <AdminBalanceSummaryRow title={t("history.balance_bonus_asset")} value={props.bonusBalance} tone="bonus" asset="EFHCb" />
    </div>
    <div className="efhc-admin-history-head">
      <h2>{t("history.operations_title")}</h2>
      <Button variant="secondary" disabled={props.awaitingUser} onClick={props.onRefresh}>{t("common.refresh")}</Button>
    </div>
    <div className="efhc-admin-history-filter-row" role="tablist" aria-label={t("history.navigation_label")}>
      {FILTERS.map(filter => <button key={filter} type="button" role="tab" aria-selected={activeFilter === filter} data-history-filter={filter} onClick={() => props.onFilterChange(filter)}><span ref={fitAdminLabel}>{t(filterLabelKey(filter))}</span></button>)}
    </div>
    {props.error && props.items.length > 0 ? <p role="status" data-admin-feedback="notice">{t("history.partial_data_warning")}</p> : null}
    {props.awaitingUser ? <TelegramEmptyState title="Введите Global ID" /> :
      readError ? <TelegramEmptyState title={t("profile.error_history")} detail={t("history.load_error")} actionLabel={t("common.refresh")} onAction={props.onRefresh} /> :
      !props.loading && props.items.length > 0 && operations.length === 0 ? <TelegramEmptyState title={`${t(filterLabelKey(activeFilter))}: ${t("history.empty_title")}`} detail={t(pageHintKey(activeFilter))} /> :
      <AdminHistoryOperationFeed items={operations} loading={props.loading} hasMore={Boolean(props.nextCursor)} onLoadMore={props.onLoadMore} />}
  </div>;
}
