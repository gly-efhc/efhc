import { transportRawRequest } from "../data/transport";
import { captureAdminSession, isAdminSessionCurrent } from "../lib/adminViewState";
import { getTelegramWebApp } from "../lib/telegram";

export type AdminLogExportScope = "bank" | "panels";
export type AdminLogExportFormat = "json" | "csv" | "txt" | "xlsx";
export type AdminLogExportRows = "100" | "1000" | "100000" | "1000000" | "all";
export type AdminLogDownloadOutcome = "requested" | "cancelled" | "unknown" | "session_changed" | "busy";

type NativeAdminLogRequest = {
  scope: AdminLogExportScope | "reports";
  format: AdminLogExportFormat;
  rows: AdminLogExportRows;
  global_id?: string;
  source?: "all" | "task" | "bank" | "withdraw" | "deposit" | "referral" | "ads" | "panel" | "exchange" | "shop" | "admin_manual";
  severity?: "all" | "attention" | "success" | "info";
  time?: "latest" | "hour" | "day" | "month" | "year";
};

let nativeDownloadInFlight = false;

export async function downloadNativeAdminLog(
  request: NativeAdminLogRequest,
): Promise<AdminLogDownloadOutcome> {
  if (nativeDownloadInFlight) return "busy";
  const adminSession = captureAdminSession();
  if (!adminSession || adminSession.expiresAt <= Date.now()) throw new Error("ADMIN_READ_CONTEXT_CHANGED");
  const confirmSession = () => isAdminSessionCurrent(adminSession) && adminSession.expiresAt > Date.now();
  const selectedGlobalId = String(request.global_id || "").trim();
  if (selectedGlobalId && !/^\d{10}$/.test(selectedGlobalId)) {
    throw new Error("admin_log_export_invalid_global_id");
  }
  nativeDownloadInFlight = true;
  try {
    const response = await transportRawRequest(
      "/admin/logs/export-ticket", "POST", {
        headers: { "Content-Type": "application/json" },
        beforeSend: confirmSession,
        body: { ...request, global_id: selectedGlobalId || null },
      },
    );
    if (!confirmSession()) return "session_changed";
    if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) {
      throw new Error("admin_log_export_failed");
    }
    const grant = await response.json();
    const prefix = request.scope === "reports"
      ? `efhc-admin-safe-logs${selectedGlobalId ? "-global-" + selectedGlobalId : ""}-`
      : selectedGlobalId
        ? `EFHC_${request.scope}_global_${selectedGlobalId}_`
        : `EFHC_${request.scope}_log_`;
    if (typeof grant?.ticket !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(grant.ticket) ||
        typeof grant?.filename !== "string" || !grant.filename.startsWith(prefix) ||
        !/^\d{4}-\d{2}-\d{2}\.(json|csv|txt|xlsx)$/.test(grant.filename.slice(prefix.length)) ||
        !grant.filename.endsWith("." + request.format)) {
      throw new Error("admin_log_export_scope_unproven");
    }
    if (!confirmSession()) return "session_changed";
    const responseUrl = new URL(response.url);
    const configuredOrigin = process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE === "demo_backend"
      ? process.env.NEXT_PUBLIC_EFHC_BACKEND_API_ORIGIN || process.env.NEXT_PUBLIC_EFHC_DEMO_API_ORIGIN || ""
      : window.location.origin;
    const expectedOrigin = new URL(configuredOrigin).origin;
    if (responseUrl.origin !== expectedOrigin || responseUrl.pathname !== "/api/admin/logs/export-ticket" ||
        responseUrl.username || responseUrl.password) throw new Error("admin_log_export_invalid_origin");
    const url = new URL("export-download", responseUrl);
    if (url.protocol !== "https:" && !(url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname))) {
      throw new Error("admin_log_export_invalid_origin");
    }
    url.searchParams.set("download_token", grant.ticket);
    const webApp = getTelegramWebApp();
    if (url.protocol === "https:" && webApp?.initData &&
        typeof webApp.downloadFile === "function" &&
        (typeof webApp.isVersionAtLeast !== "function" || webApp.isVersionAtLeast("8.0"))) {
      return await new Promise<AdminLogDownloadOutcome>((resolve, reject) => {
        let settled = false;
        const settle = (result: AdminLogDownloadOutcome) => {
          if (settled) return;
          settled = true;
          window.clearTimeout(timer);
          resolve(result);
        };
        const timer = window.setTimeout(() => settle("unknown"), 120_000);
        try {
          webApp.downloadFile({ url: url.href, file_name: grant.filename }, (accepted: unknown) => {
            settle(accepted === true ? "requested" : accepted === false ? "cancelled" : "unknown");
          });
        } catch (error) {
          if (!settled) {
            settled = true;
            window.clearTimeout(timer);
            reject(error);
          }
        }
      });
    }
    // An older Telegram host or browser uses the same HTTPS file, never a Blob.
    const anchor = document.createElement("a");
    anchor.href = url.href;
    anchor.download = grant.filename;
    anchor.rel = "noopener noreferrer";
    anchor.referrerPolicy = "no-referrer";
    document.body.appendChild(anchor);
    try { anchor.click(); } finally { anchor.remove(); }
    return "requested";
  } finally {
    nativeDownloadInFlight = false;
  }
}

export async function downloadAdminLogExport(
  scope: AdminLogExportScope,
  format: AdminLogExportFormat,
  rows: AdminLogExportRows = "100000",
  globalId?: string | null,
): Promise<void> {
  await downloadNativeAdminLog({ scope, format, rows, global_id: globalId || undefined });
}
