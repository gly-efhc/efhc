import { transportRawRequest } from "../data/transport";
import { captureAdminSession, isAdminSessionCurrent } from "../lib/adminViewState";
import { journalExportErrorCode, preparedDownloadUrl, runPreparedDownload, verifyPreparedResponseOrigin } from "../lib/preparedFileDownload";
import { newIdempotencyKey } from "../lib/idempotency";

export type AdminLogExportScope = "bank" | "panels";
export type AdminLogExportFormat = "json" | "csv" | "txt" | "xlsx";
export type AdminLogExportRows = "100" | "1000" | "100000" | "1000000" | "all";
export type AdminLogDownloadOutcome = "requested" | "telegram_sent" | "cancelled" | "unknown" | "session_changed" | "busy";

type NativeAdminLogRequest = {
  scope: AdminLogExportScope | "reports" | "bonuses" | "referrals" | "withdrawals" | "orders" | "user_orders" | "vip_issuance" | "deposits" | "vip_map" | "economy_monthly";
  format: AdminLogExportFormat;
  rows: AdminLogExportRows;
  global_id?: string;
  month_start?: string;
  year?: number;
  source?: "all" | "task" | "bank" | "withdraw" | "deposit" | "referral" | "ads" | "panel" | "exchange" | "shop" | "admin_manual";
  severity?: "all" | "attention" | "success" | "info";
  time?: "latest" | "hour" | "day" | "month" | "year";
  bonus_source?: "all" | "tasks" | "referrals" | "manual";
  bonus_period?: "all" | "24h" | "7d" | "30d" | "90d" | "custom";
  date_from?: string | null;
  date_to?: string | null;
  vip_status?: "all" | "waiting" | "issued" | "rejected";
  wallet_search?: string;
  map_state?: "all" | "available" | "unavailable" | "occupied" | "not-listed";
  map_search?: string;
};

export async function downloadNativeAdminLog(
  request: NativeAdminLogRequest,
  options: { signal?: AbortSignal; stillCurrent?: () => boolean } = {},
): Promise<AdminLogDownloadOutcome> {
  const adminSession = captureAdminSession();
  if (!adminSession || adminSession.expiresAt <= Date.now()) throw new Error("ADMIN_READ_CONTEXT_CHANGED");
  const confirmSession = () => isAdminSessionCurrent(adminSession) && adminSession.expiresAt > Date.now() &&
    !options.signal?.aborted && (!options.stillCurrent || options.stillCurrent());
  const selectedGlobalId = String(request.global_id || "").trim();
  const monthValid = /^\d{4}-(0[1-9]|1[0-2])-01$/.test(request.month_start ?? "");
  const yearValid = typeof request.year === "number" && Number.isInteger(request.year) && request.year >= 2026 && request.year <= 2029;
  if (request.scope === "economy_monthly" && (selectedGlobalId || request.format !== "xlsx" || request.rows !== "all" ||
      !(monthValid && request.year === undefined || yearValid && request.month_start === undefined))) {
    throw new Error("admin_log_export_scope_unproven");
  }
  if (request.scope !== "economy_monthly" && (request.month_start !== undefined || request.year !== undefined)) {
    throw new Error("admin_log_export_scope_unproven");
  }
  if (selectedGlobalId && !/^\d{10}$/.test(selectedGlobalId)) {
    throw new Error("admin_log_export_invalid_global_id");
  }
  if (["reports", "bonuses", "referrals", "user_orders"].includes(request.scope) && !selectedGlobalId) {
    throw new Error("admin_log_export_invalid_global_id");
  }
  const outcome = await runPreparedDownload("admin:" + JSON.stringify(request), confirmSession, async (delivery) => {
    const response = await transportRawRequest(
      `/admin/logs/export-ticket?delivery=${delivery}`, "POST", {
        headers: { "Content-Type": "application/json" },
        idempotencyKey: newIdempotencyKey(),
        beforeSend: confirmSession,
        signal: options.signal,
        body: { ...request, global_id: selectedGlobalId || null },
      },
    );
    if (!confirmSession()) return null;
    if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) {
      const failure = await response.json().catch(() => null);
      if (failure?.detail === "ADMIN_LOG_EXPORT_CAPACITY") throw new Error("ADMIN_LOG_EXPORT_CAPACITY");
      if (request.scope === "economy_monthly" && (failure?.detail === "ECONOMY_MONTH_NO_COMPLETED_DAYS" ||
          failure?.detail === "ECONOMY_MONTH_NOT_AVAILABLE" || failure?.detail === "ECONOMY_YEAR_NOT_AVAILABLE")) throw new Error(failure.detail);
      const code = journalExportErrorCode(failure?.detail);
      if (code) throw new Error(code);
      throw new Error("admin_log_export_failed");
    }
    const grant = await response.json();
    const globalHyphen = selectedGlobalId ? "-global-" + selectedGlobalId : "";
    const globalUnderscore = selectedGlobalId ? "_global_" + selectedGlobalId + "_" : "_log_";
    const prefixes: Record<NativeAdminLogRequest["scope"], string> = {
      bank: "EFHC_bank" + globalUnderscore,
      panels: "EFHC_panels" + globalUnderscore,
      reports: "efhc-admin-safe-logs" + globalHyphen + "-",
      bonuses: "EFHC_bonus_" + selectedGlobalId + "_",
      referrals: "EFHC_referrals_" + selectedGlobalId + "_",
      withdrawals: "EFHC_withdrawals" + globalUnderscore,
      orders: "efhc-shop-orders-",
      user_orders: "efhc-shop-orders-global-" + selectedGlobalId + "-",
      vip_issuance: "efhc-vip-nft-issuance" + globalHyphen + "-",
      deposits: "efhc-direct-deposits" + globalHyphen + "-",
      vip_map: "efhc-vip-number-map" + globalHyphen + "-",
      economy_monthly: request.year !== undefined ? "EFHC_economy_yearly_" : "EFHC_economy_monthly_",
    };
    const prefix = prefixes[request.scope];
    const economyFilename = request.year !== undefined ? `EFHC_economy_yearly_${request.year}-01-01.xlsx` : `EFHC_economy_monthly_${request.month_start}.xlsx`;
    if (request.scope === "economy_monthly" && grant?.filename !== economyFilename) {
      throw new Error("admin_log_export_scope_unproven");
    }
    if (typeof grant?.filename !== "string" || !grant.filename.startsWith(prefix) ||
        !/^\d{4}-\d{2}-\d{2}\.(?:(json|csv|txt)(?:\.zip)?|xlsx)$/.test(grant.filename.slice(prefix.length)) ||
        !(grant.filename.endsWith("." + request.format) || (request.format !== "xlsx" && grant.filename.endsWith("." + request.format + ".zip")))) {
      throw new Error("admin_log_export_scope_unproven");
    }
    if (!confirmSession()) return null;
    verifyPreparedResponseOrigin(response.url, "/api/admin/logs/export-ticket", "admin_log_export_invalid_origin");
    if (delivery === "telegram" && grant.delivery === "telegram" && grant.ticket === undefined) {
      return { telegram: true as const, filename: grant.filename };
    }
    if (delivery !== "browser" || grant.delivery || typeof grant.ticket !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(grant.ticket)) {
      throw new Error("admin_log_export_scope_unproven");
    }
    const url = preparedDownloadUrl(response.url, "/api/admin/logs/export-ticket",
      grant.ticket, "admin_log_export_invalid_origin");
    return { url, filename: grant.filename };
  });
  if (outcome === "busy") throw new Error("ADMIN_LOG_EXPORT_BUSY");
  return outcome;
}

export async function downloadAdminLogExport(
  scope: AdminLogExportScope,
  format: AdminLogExportFormat,
  rows: AdminLogExportRows = "100000",
  globalId?: string | null,
): Promise<void> {
  await downloadNativeAdminLog({ scope, format, rows, global_id: globalId || undefined });
}
