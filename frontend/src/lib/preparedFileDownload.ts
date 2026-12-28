import { isTelegramMiniApp } from "./telegram";
import { demoApiOrigin } from "../demo/config";

export type PreparedDownloadOutcome = "requested" | "telegram_sent" | "cancelled" | "unknown" | "busy" | "session_changed";
export type ExportDeliveryChannel = "browser" | "telegram";
export type PreparedDownloadFile = { url: URL; filename: string };
type TelegramReceipt = { telegram: true; filename: string };

export const JOURNAL_EXPORT_FEEDBACK = "efhc:journal-export-feedback";
export type JournalExportFeedback = { role: "user" | "admin"; stage: "waiting" | "sent" };
let inFlight = false;

/** Verify the role's response source before accepting either delivery receipt. */
export function verifyPreparedResponseOrigin(
  responseUrl: string,
  ticketPath: "/api/profile/history/export-ticket" | "/api/admin/logs/export-ticket",
  invalidOriginCode: string,
): string {
  try {
    const expectedOrigin = process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE === "demo_backend"
      ? demoApiOrigin() : window.location.origin;
    const response = new URL(responseUrl);
    if (response.origin !== expectedOrigin || response.pathname !== ticketPath ||
        response.username || response.password || response.hash ||
        (response.protocol !== "https:" && !(response.protocol === "http:" &&
          ["localhost", "127.0.0.1"].includes(response.hostname)))) throw new Error();
    return expectedOrigin;
  } catch {
    throw new Error(invalidOriginCode);
  }
}

export function preparedDownloadUrl(
  responseUrl: string,
  ticketPath: "/api/profile/history/export-ticket" | "/api/admin/logs/export-ticket",
  ticket: string,
  invalidOriginCode: string,
): URL {
  const expectedOrigin = verifyPreparedResponseOrigin(responseUrl, ticketPath, invalidOriginCode);
  const url = new URL(ticketPath.replace(/export-ticket$/, "export-download"), expectedOrigin);
  url.searchParams.set(ticketPath === "/api/admin/logs/export-ticket" ? "download_token" : "ticket", ticket);
  return url;
}

function browserDownload(file: PreparedDownloadFile): PreparedDownloadOutcome {
  const anchor = document.createElement("a");
  anchor.href = file.url.href;
  anchor.download = file.filename;
  anchor.rel = "noopener noreferrer";
  anchor.referrerPolicy = "no-referrer";
  document.body.appendChild(anchor);
  try { anchor.click(); } finally { anchor.remove(); }
  return "requested";
}

function publishFeedback(key: string, stage: JournalExportFeedback["stage"]) {
  window.dispatchEvent(new CustomEvent<JournalExportFeedback>(JOURNAL_EXPORT_FEEDBACK, {
    detail: { role: key.startsWith("admin:") ? "admin" : "user", stage },
  }));
}

export const JOURNAL_EXPORT_ERROR_KEYS = {
  JOURNAL_EXPORT_PAYMENT_REQUIRED: "history.export_payment_required",
  JOURNAL_EXPORT_BUSY: "history.export_busy",
  JOURNAL_EXPORT_ALREADY_PROCESSED: "history.export_busy",
  JOURNAL_EXPORT_INSUFFICIENT_FUNDS: "history.export_insufficient_funds",
  JOURNAL_EXPORT_TOO_LARGE: "history.export_too_large",
  JOURNAL_EXPORT_TELEGRAM_REQUIRED: "history.export_telegram_required",
  JOURNAL_EXPORT_TELEGRAM_REJECTED: "history.export_telegram_rejected",
  JOURNAL_EXPORT_TELEGRAM_UNCERTAIN: "history.export_telegram_uncertain",
} as const;

export function journalExportErrorCode(detail: unknown): string | null {
  return typeof detail === "string" && Object.prototype.hasOwnProperty.call(JOURNAL_EXPORT_ERROR_KEYS, detail)
    ? detail : null;
}

/** Exactly one role-authorized preparation; the server sends Telegram documents. */
export async function runPreparedDownload(
  key: string,
  current: () => boolean,
  prepare: (delivery: ExportDeliveryChannel) => Promise<PreparedDownloadFile | TelegramReceipt | null>,
): Promise<PreparedDownloadOutcome> {
  if (!current()) return "session_changed";
  if (inFlight) return "busy";
  inFlight = true;
  try {
    const delivery: ExportDeliveryChannel = isTelegramMiniApp() ? "telegram" : "browser";
    if (delivery === "telegram") publishFeedback(key, "waiting");
    const result = await prepare(delivery);
    if (!result || !current()) return "session_changed";
    if ("telegram" in result) {
      if (delivery !== "telegram") throw new Error("FILE_DOWNLOAD_GRANT_INVALID");
      publishFeedback(key, "sent");
      return "telegram_sent";
    }
    if (delivery !== "browser") throw new Error("FILE_DOWNLOAD_GRANT_INVALID");
    return browserDownload(result);
  } finally {
    inFlight = false;
  }
}
