import React, { useCallback, useEffect, useMemo, useState } from "react";

import { useLargeAdminFilter } from "../../hooks/admin/useLargeAdminFilter";
import {
  ADMIN_LOGS_TRANSFERS_PATH,
} from "../../lib/api/generated/adminSeams";

import { AdminCompactOperationList } from "./AdminCompactOperationList";
import { Button } from "../ui/Button";
import { adminSafeLoadError } from "../../lib/adminError";
import { useAdminFirstPage, useAdminLinkedTransport } from "../../queries/useAdminLinkedTransport";
import { isAdminVisualProofMode } from "../../proof/visualProofMode";
import { formatFixedDown } from "../../lib/format";
import { buildSimpleXlsx, downloadBlob } from "../../lib/export/simpleXlsx";
import type { DbId } from "../../types/db-id";
import type { GlobalId } from "../../types/identity";


type SeverityFilter = "all" | "attention" | "success" | "info";
type SourceFilter =
  | "all"
  | "task"
  | "bank"
  | "withdraw"
  | "deposit"
  | "referral"
  | "ads"
  | "panel"
  | "exchange"
  | "shop"
  | "admin_manual";
type TimeFilter = "latest" | "hour" | "day" | "month" | "year";

type TransferLogItem = {
  id: DbId;
  global_id?: string | null;
  amount: string;
  direction: string;
  balance_type: string;
  reason: string;
  created_at: string;
};

type TransferLogsOut = {
  ok: boolean;
  items: TransferLogItem[];
  next_cursor: string | null;
};

type DashboardEvent = {
  id: string;
  title: string;
  description: string;
  severity: "success" | "attention" | "info";
  source: SourceFilter;
  amountD8: string;
  amountLabel: string;
  balanceLabel: string;
  directionLabel: string;
  createdAt: string;
  redactedFields: number;
};

const EMPTY_RESPONSE: TransferLogsOut = {
  ok: false,
  items: [],
  next_cursor: null,
};

const VISUAL_PROOF_RESPONSE: TransferLogsOut = {
  ok: true,
  items: [
    {
      id: "156801" as DbId,
      amount: "100.00000000",
      direction: "user_credit",
      balance_type: "main",
      reason: "deposit credited · signature [REDACTED]",
      created_at: "2026-07-21T10:30:00Z",
    },
    {
      id: "156802" as DbId,
      amount: "25.00000000",
      direction: "user_debit",
      balance_type: "main",
      reason: "withdraw review · proof <redacted>",
      created_at: "2026-07-21T10:31:00Z",
    },
    {
      id: "156803" as DbId,
      amount: "5.00000000",
      direction: "user_credit",
      balance_type: "bonus",
      reason: "task bonus · safe summary",
      created_at: "2026-07-21T10:32:00Z",
    },
  ],
  next_cursor: null,
};

const SOURCE_OPTIONS: Array<{ key: SourceFilter; label: string }> = [
  { key: "all", label: "Все источники" },
  { key: "task", label: "Задачи" },
  { key: "bank", label: "Банк" },
  { key: "withdraw", label: "Выводы" },
  { key: "deposit", label: "Депозиты" },
  { key: "referral", label: "Рефералы" },
  { key: "ads", label: "Реклама" },
  { key: "panel", label: "Панели" },
  { key: "exchange", label: "Обмен" },
  { key: "shop", label: "Магазин" },
  { key: "admin_manual", label: "Ручные Admin-операции" },
];

const SEVERITY_OPTIONS: Array<{ key: SeverityFilter; label: string }> = [
  { key: "all", label: "Все статусы" },
  { key: "attention", label: "Внимание" },
  { key: "success", label: "Успешные" },
  { key: "info", label: "Инфо" },
];

const TIME_OPTIONS: Array<{ key: TimeFilter; label: string }> = [
  { key: "latest", label: "Последние" },
  { key: "hour", label: "За час" },
  { key: "day", label: "За сутки" },
  { key: "month", label: "За месяц" },
  { key: "year", label: "За год" },
];


function scopedLogErrorMessage(error: unknown): string {
  const code = error instanceof Error ? error.message : "";
  if (code === "admin_logs_selected_global_id_scope_unproven" || code === "admin_logs_export_scope_violation") {
    return "Операция заблокирована: сервер не подтвердил, что журнал ограничен выбранным Global ID.";
  }
  if (code === "admin_logs_scoped_export_unavailable_in_visual_proof") {
    return "Выгрузка по Global ID недоступна без подтверждённого server scope.";
  }
  return adminSafeLoadError(error);
}

function safeText(value: unknown): string {
  const text = String(value ?? "").trim();
  return text || "—";
}

function amountLabel(value: string): string {
  return formatFixedDown(value, 8);
}

function balanceTypeLabel(value: string): string {
  if (value === "main") return "основной баланс";
  if (value === "bonus") return "бонусный баланс";
  if (value === "bank") return "банк";
  return "тип баланса скрыт";
}

function directionLabel(value: string): string {
  if (value === "user_credit") return "зачисление пользователю";
  if (value === "user_debit") return "списание пользователя";
  if (value === "bank_credit") return "зачисление банку";
  if (value === "bank_debit") return "списание банка";
  return "операция";
}

function sourceFromReason(reason: string): SourceFilter {
  const value = reason.toLowerCase();
  if (value.includes("task")) return "task";
  if (value.includes("withdraw")) return "withdraw";
  if (value.includes("deposit") || value.includes("ton")) return "deposit";
  if (value.includes("bank") || value.includes("mint") || value.includes("burn")) {
    return "bank";
  }
  if (value.includes("referral") || value.includes("refer")) return "referral";
  if (value.includes("advert") || value.includes("rewarded_ad") || value.includes("ad_bonus")) return "ads";
  if (value.includes("panel")) return "panel";
  if (value.includes("exchange") || value.includes("convert")) return "exchange";
  if (value.includes("shop") || value.includes("purchase") || value.includes("nft") || value.includes("vip")) return "shop";
  if (value.includes("admin") || value.includes("manual")) return "admin_manual";
  return "all";
}

function eventSeverity(item: TransferLogItem): DashboardEvent["severity"] {
  const reason = item.reason.toLowerCase();
  if (reason.includes("reject") || reason.includes("fail")) return "attention";
  if (item.direction === "user_debit") return "attention";
  if (item.direction === "user_credit") return "success";
  return "info";
}

function titleForEvent(item: TransferLogItem): string {
  const source = sourceFromReason(item.reason);
  if (source === "task") return "Task bonus event";
  if (source === "withdraw") return "Withdrawal money-path event";
  if (source === "deposit") return "Deposit ledger event";
  if (source === "bank") return "Bank ledger event";
  if (source === "referral") return "Referral ledger event";
  if (source === "ads") return "Advertising ledger event";
  if (source === "panel") return "Panel ledger event";
  if (source === "exchange") return "Exchange ledger event";
  if (source === "shop") return "Shop ledger event";
  if (source === "admin_manual") return "Manual Admin ledger event";
  return "Ledger event";
}

function toEvent(item: TransferLogItem): DashboardEvent {
  const severity = eventSeverity(item);
  const redactedFields = [
    "[REDACTED]",
    "•••",
    "<redacted>",
  ].filter((marker) => item.reason.includes(marker)).length;
  return {
    id: String(item.id),
    title: titleForEvent(item),
    description: safeText(item.reason),
    severity,
    source: sourceFromReason(item.reason),
    amountD8: formatFixedDown(item.amount, 8),
    amountLabel: amountLabel(item.amount),
    balanceLabel: balanceTypeLabel(item.balance_type),
    directionLabel: directionLabel(item.direction),
    createdAt: safeText(item.created_at),
    redactedFields,
  };
}

function withinTimeFilter(event: DashboardEvent, filter: TimeFilter): boolean {
  if (filter === "latest") return true;
  const ts = Date.parse(event.createdAt);
  if (!Number.isFinite(ts)) return true;
  const diffMs = Date.now() - ts;
  if (filter === "hour") return diffMs <= 60 * 60 * 1000;
  if (filter === "day") return diffMs <= 24 * 60 * 60 * 1000;
  if (filter === "month") return diffMs <= 30 * 24 * 60 * 60 * 1000;
  return diffMs <= 365 * 24 * 60 * 60 * 1000;
}




type SafeLogExportTextFormat = "json" | "csv" | "txt";
type SafeLogExportFormat = SafeLogExportTextFormat | "xlsx";
type SafeLogExportFilters = {
  source: SourceFilter;
  severity: SeverityFilter;
  time: TimeFilter;
};

function safeLogFilterLabels(filters: SafeLogExportFilters) {
  return {
    source: SOURCE_OPTIONS.find((option) => option.key === filters.source)?.label ?? filters.source,
    severity: SEVERITY_OPTIONS.find((option) => option.key === filters.severity)?.label ?? filters.severity,
    time: TIME_OPTIONS.find((option) => option.key === filters.time)?.label ?? filters.time,
  };
}

function safeLogExportRows(events: DashboardEvent[]) {
  return events.map((event) => ({
    event_id: event.id,
    title: event.title,
    summary: event.description,
    severity: event.severity,
    source: event.source,
    amount_d8: event.amountD8,
    balance: event.balanceLabel,
    direction: event.directionLabel,
    created_at: event.createdAt,
    redacted_fields: event.redactedFields,
  }));
}

function csvCell(value: unknown): string {
  const text = String(value ?? "");
  return `"${text.replace(/"/g, '""')}"`;
}

function safeLogExportBody(
  events: DashboardEvent[],
  format: SafeLogExportTextFormat,
  generatedAt: string,
  filters: SafeLogExportFilters,
): string {
  const rows = safeLogExportRows(events);
  const filterLabels = safeLogFilterLabels(filters);
  if (format === "json") {
    return JSON.stringify({
      kind: "efhc_admin_safe_logs",
      generated_at: generatedAt,
      count: rows.length,
      filters: filterLabels,
      safety: "sanitized transfer-log snapshot; raw payload, secrets and idempotency data excluded",
      items: rows,
    }, null, 2);
  }
  if (format === "csv") {
    const headers = [
      "event_id", "title", "summary", "severity", "source",
      "amount_d8", "balance", "direction", "created_at",
      "redacted_fields",
    ];
    return [
      headers.join(","),
      ...rows.map((row) => headers.map((key) =>
        csvCell(row[key as keyof typeof row]),
      ).join(",")),
    ].join("\n");
  }
  return [
    "EFHC Admin — безопасная выгрузка журнала для анализа",
    `Сформировано: ${generatedAt}`,
    `Событий: ${rows.length}`,
    `Фильтры: источник=${filterLabels.source}; статус=${filterLabels.severity}; период=${filterLabels.time}`,
    "Raw payload, secrets, idempotency data: excluded",
    "",
    ...rows.map((row) => [
      `#${row.event_id} · ${row.title} · ${row.severity}`,
      `${row.amount_d8} EFHC · ${row.direction} · ${row.balance}`,
      `${row.source} · ${row.created_at}`,
      row.summary,
      `Скрыто полей: ${row.redacted_fields}`,
    ].join("\n")),
  ].join("\n\n");
}

function downloadSafeLogs(
  events: DashboardEvent[],
  format: SafeLogExportFormat,
  filters: SafeLogExportFilters,
  scopedGlobalId = "",
): void {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  const generatedAt = new Date().toISOString();
  if (format === "xlsx") {
    const rows = safeLogExportRows(events);
    const filterLabels = safeLogFilterLabels(filters);
    const table: Array<Array<unknown>> = [
      ["EFHC Admin — безопасная выгрузка журнала для анализа"],
      ["Сформировано", generatedAt],
      ["Событий", rows.length],
      ["Фильтр: источник", filterLabels.source],
      ["Фильтр: статус", filterLabels.severity],
      ["Фильтр: период", filterLabels.time],
      ["Safety", "Raw payload, secrets, idempotency data: excluded"],
      [],
      [
        "event_id", "title", "summary", "severity", "source",
        "amount_d8", "balance", "direction", "created_at",
        "redacted_fields",
      ],
      ...rows.map((row) => [
        row.event_id, row.title, row.summary, row.severity, row.source,
        row.amount_d8, row.balance, row.direction, row.created_at,
        row.redacted_fields,
      ]),
    ];
    downloadBlob(
      buildSimpleXlsx(table, "Admin logs"),
      scopedGlobalId
        ? `efhc-admin-safe-logs-global-${scopedGlobalId}-${generatedAt.slice(0, 10)}.xlsx`
        : `efhc-admin-safe-logs-${generatedAt.slice(0, 10)}.xlsx`,
    );
    return;
  }
  const body = safeLogExportBody(events, format, generatedAt, filters);
  const mime = format === "json"
    ? "application/json;charset=utf-8"
    : format === "csv"
      ? "text/csv;charset=utf-8"
      : "text/plain;charset=utf-8";
  const blob = new Blob([body], { type: mime });
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = scopedGlobalId
    ? `efhc-admin-safe-logs-global-${scopedGlobalId}-${generatedAt.slice(0, 10)}.${format}`
    : `efhc-admin-safe-logs-${generatedAt.slice(0, 10)}.${format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
}

type AdminLogsEventsDashboardRuntimeProps = {
  selectedGlobalId?: GlobalId | null;
  selectionRestored?: boolean;
};

export function AdminLogsEventsDashboardRuntime({
  selectedGlobalId = null,
  selectionRestored = true,
}: AdminLogsEventsDashboardRuntimeProps = {}) {
  const visualProof = isAdminVisualProofMode();
  const adminApiRequest = useAdminLinkedTransport();
  const params = new URLSearchParams({ limit: "20" });
  if (selectedGlobalId) params.set("global_id", selectedGlobalId);
  const page = useAdminFirstPage<TransferLogsOut>(
    ADMIN_LOGS_TRANSFERS_PATH, params.toString(), selectionRestored && !visualProof,
  );
  const response = visualProof && !selectedGlobalId ? VISUAL_PROOF_RESPONSE
    : selectionRestored && !visualProof ? page.data?.result ?? EMPTY_RESPONSE : EMPTY_RESPONSE;
  const loading = page.isLoading;
  const [exporting, setExporting] = useState<SafeLogExportFormat | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const error = exportError ?? (visualProof && selectedGlobalId
    ? "Scoped Global ID view недоступен в visual-proof режиме без server authority."
    : page.error ? scopedLogErrorMessage(page.error) : null);
  const [source, setSource] = useState<SourceFilter>("all");
  const [severity, setSeverity] = useState<SeverityFilter>("all");
  const [time, setTime] = useState<TimeFilter>("latest");
  const [pendingSource, setPendingSource] = useState<SourceFilter>("all");
  const [pendingSeverity, setPendingSeverity] = useState<SeverityFilter>("all");
  const [pendingTime, setPendingTime] = useState<TimeFilter>("latest");
  const [filterApplyPressed, setFilterApplyPressed] = useState(false);

  function refresh() {
    setExportError(null);
    if (selectionRestored && !visualProof) void page.refetch({ cancelRefetch: false });
  }

  useEffect(() => {
    if (!filterApplyPressed) return;
    const timer = window.setTimeout(() => setFilterApplyPressed(false), 420);
    return () => window.clearTimeout(timer);
  }, [filterApplyPressed]);

  const applyPendingFilters = useCallback(() => {
    setSource(pendingSource);
    setSeverity(pendingSeverity);
    setTime(pendingTime);
    setFilterApplyPressed(true);
  }, [pendingSeverity, pendingSource, pendingTime]);

  const selectedScopeProven = useMemo(() => {
    const scopedGlobalId = /^\d{10}$/.test(String(selectedGlobalId || ""))
      ? String(selectedGlobalId)
      : "";
    if (!scopedGlobalId) return true;
    return (response.items || []).every(
      (item) => String(item.global_id || "").trim() === scopedGlobalId,
    );
  }, [response.items, selectedGlobalId]);

  const events = useMemo(
    () => selectedScopeProven ? (response.items || []).map(toEvent) : [],
    [response.items, selectedScopeProven],
  );
  const syncEventFilter = useCallback(
    (event: DashboardEvent) => {
      const sourceOk = source === "all" || event.source === source;
      const severityOk =
        severity === "all" || event.severity === severity;
      return sourceOk && severityOk && withinTimeFilter(event, time);
    },
    [severity, source, time],
  );
  const largeFilter = useLargeAdminFilter(
    events,
    "logs",
    { now: Date.now(), severity, source, time },
    syncEventFilter,
  );
  const visibleEvents = largeFilter.filtered;
  const downloadAllSafeLogs = useCallback(async (format: SafeLogExportFormat) => {
    if (exporting) return;
    setExporting(format);
    setExportError(null);
    try {
      const scopedGlobalId = /^\d{10}$/.test(String(selectedGlobalId || "")) ? String(selectedGlobalId) : "";
      if (visualProof) {
        if (scopedGlobalId) throw new Error("admin_logs_scoped_export_unavailable_in_visual_proof");
        downloadSafeLogs(visibleEvents, format, { source, severity, time });
        return;
      }
      const collected: TransferLogItem[] = [];
      const seenIds = new Set<string>();
      const seenCursors = new Set<string>();
      let cursor: string | null = null;
      do {
        const params = new URLSearchParams({ limit: "80" });
        if (scopedGlobalId) params.set("global_id", scopedGlobalId);
        if (cursor) params.set("cursor", cursor);
        const page = await adminApiRequest<TransferLogsOut>(
          `${ADMIN_LOGS_TRANSFERS_PATH}?${params.toString()}`,
          "GET", {}, "live",
        );
        if (!page.ok || !Array.isArray(page.items)) throw new Error("admin_logs_export_invalid_page");
        for (const item of page.items) {
          if (scopedGlobalId && String(item.global_id || "").trim() !== scopedGlobalId) {
            throw new Error("admin_logs_export_scope_violation");
          }
          const id = String(item.id);
          if (!seenIds.has(id)) {
            seenIds.add(id);
            collected.push(item);
          }
        }
        const next = page.next_cursor || null;
        if (!next || seenCursors.has(next)) break;
        seenCursors.add(next);
        cursor = next;
      } while (cursor);
      const exportEvents = collected.map(toEvent).filter(syncEventFilter);
      downloadSafeLogs(exportEvents, format, { source, severity, time }, scopedGlobalId);
    } catch (err: unknown) {
      setExportError(scopedLogErrorMessage(err));
    } finally {
      setExporting(null);
    }
  }, [adminApiRequest, exporting, selectedGlobalId, severity, source, syncEventFilter, time, visualProof, visibleEvents]);

  return (
    <section
      className="efhc-admin-logs-events-dashboard efhc-admin-section-card rounded-3xl border p-4 grid gap-3 min-w-0"
      data-admin-primitive="section"
      data-admin-reports-list-mode="global-id-only-v431"
      data-admin-logs-events-dashboard-runtime="1490"
      data-admin-reports-black-violet="v435"
      data-admin-logs-events-truth="read-only-transfer-log-snapshot"
      data-admin-logs-events-no-write-actions="true"
      data-admin-logs-events-no-raw-payload="true"
      data-admin-logs-events-no-debug-json="true"
      data-admin-logs-events-no-secrets="true"
      data-admin-logs-events-no-fake-timeseries="true"
      data-grafana-reference-only="true"
      data-sandbox-reference-only="true"
      data-admin-worker-filter={largeFilter.workerActive ? "active" : "idle"}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold">Журналы</h2>
        <Button
          variant="secondary"
          className={filterApplyPressed ? "is-pressed" : ""}
          data-admin-log-filter-apply-v440
          aria-pressed={filterApplyPressed}
          onClick={applyPendingFilters}
        >Применить фильтры</Button>
      </div>
      <div className="grid grid-cols-2 gap-2" data-admin-log-export-filters="v440">
        <label className="grid gap-1 min-w-0">
          <span className="efhc-admin-control-label">Источник</span>
          <select className="efhc-input w-full min-w-0" value={pendingSource} onChange={(e) => setPendingSource(e.target.value as SourceFilter)}>
            {SOURCE_OPTIONS.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
          </select>
        </label>
        <label className="grid gap-1 min-w-0">
          <span className="efhc-admin-control-label">Статус</span>
          <select className="efhc-input w-full min-w-0" value={pendingSeverity} onChange={(e) => setPendingSeverity(e.target.value as SeverityFilter)}>
            {SEVERITY_OPTIONS.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
          </select>
        </label>
        <label className="grid gap-1 min-w-0 col-span-2">
          <span className="efhc-admin-control-label">Период</span>
          <select className="efhc-input w-full min-w-0" value={pendingTime} onChange={(e) => setPendingTime(e.target.value as TimeFilter)}>
            {TIME_OPTIONS.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
          </select>
        </label>
      </div>
      <div className="efhc-admin-log-export-strip efhc-admin-reports-export-v440" data-admin-safe-log-export="json-csv-txt-xlsx" data-admin-safe-log-export-filtered="v440">
        {(["json", "csv", "txt", "xlsx"] as const).map((format) => (
          <Button key={format} variant="secondary" className="w-full min-w-0" disabled={Boolean(exporting) || !selectionRestored}
            aria-busy={exporting === format} data-admin-safe-log-export={format}
            onClick={() => void downloadAllSafeLogs(format)}>{format.toUpperCase()}</Button>
        ))}
      </div>
      {error ? <div className="grid gap-2" role="alert" data-admin-feedback="error">
        <p>{error}</p><Button variant="secondary" onClick={refresh} disabled={loading}>Обновить</Button>
      </div> : null}
      {selectedGlobalId && selectionRestored && !loading ? (
        selectedScopeProven && visibleEvents.length ? (
          <AdminCompactOperationList rows={visibleEvents.map((event) => ({
            id: event.id,
            operation: `${SOURCE_OPTIONS.find((o) => o.key === event.source)?.label ?? "Событие"} · ${SEVERITY_OPTIONS.find((o) => o.key === event.severity)?.label ?? "Инфо"}`,
            amount: `${event.amountLabel} EFHC`,
            subject: `Global ID ${selectedGlobalId}`,
            time: new Date(event.createdAt).toLocaleString("ru-RU"),
          }))} />
        ) : !error ? (
          <div data-admin-feedback="notice" data-admin-logs-list-mode="selected-global-id-v431">
            {selectedScopeProven ? `Для Global ID ${selectedGlobalId} событий по текущим фильтрам не найдено.` : "Сервер не подтвердил выбранный Global ID."}
          </div>
        ) : null
      ) : null}
    </section>
  );
}
