import { getTelegramWebApp, isTelegramMiniApp } from "./telegram";
import { demoApiOrigin } from "../demo/config";

export type PreparedDownloadOutcome = "requested" | "cancelled" | "unknown" | "busy" | "session_changed";
export type PreparedDownloadFile = { url: URL; filename: string };
type PendingDownload = {
  key: string;
  file: PreparedDownloadFile;
  current: () => boolean;
  expiresAt: number;
};

let inFlight = false;
let pendingNativeFailure: PendingDownload | null = null;

/** Each role supplies its own trusted response contract; only file delivery is shared. */
export function preparedDownloadUrl(
  responseUrl: string,
  ticketPath: "/api/profile/history/export-ticket" | "/api/admin/logs/export-ticket",
  ticket: string,
  invalidOriginCode: string,
): URL {
  try {
    const expectedOrigin = process.env.NEXT_PUBLIC_EFHC_DATA_SOURCE === "demo_backend"
      ? demoApiOrigin() : window.location.origin;
    const response = new URL(responseUrl);
    if (response.origin !== expectedOrigin || response.pathname !== ticketPath ||
        response.username || response.password || response.hash) throw new Error();
    const url = new URL(ticketPath.replace(/export-ticket$/, "export-download"), expectedOrigin);
    if (url.protocol !== "https:" && !(url.protocol === "http:" &&
      ["localhost", "127.0.0.1"].includes(url.hostname))) throw new Error();
    url.searchParams.set(ticketPath === "/api/admin/logs/export-ticket" ? "download_token" : "ticket", ticket);
    return url;
  } catch {
    throw new Error(invalidOriginCode);
  }
}

function browserDownload(file: PreparedDownloadFile, explicitlyRetry: boolean): PreparedDownloadOutcome {
  const webApp = getTelegramWebApp();
  // An explicit second user click may open the original prepared link in the
  // browser after a synchronous native failure. Never auto-retry cancellation.
  if (explicitlyRetry && isTelegramMiniApp() && file.url.protocol === "https:" &&
      typeof webApp?.openLink === "function") {
    webApp.openLink(file.url.href);
    return "requested";
  }
  const anchor = document.createElement("a");
  anchor.href = file.url.href;
  anchor.download = file.filename;
  anchor.rel = "noopener noreferrer";
  anchor.referrerPolicy = "no-referrer";
  document.body.appendChild(anchor);
  try { anchor.click(); } finally { anchor.remove(); }
  return "requested";
}

/** Exactly one app-wide delivery operation. USER and ADMIN prepare independently. */
export async function runPreparedDownload(
  key: string,
  current: () => boolean,
  prepare: () => Promise<PreparedDownloadFile | null>,
): Promise<PreparedDownloadOutcome> {
  if (!current()) return "session_changed";
  if (inFlight) return "busy";
  inFlight = true;
  try {
    const retry = pendingNativeFailure;
    pendingNativeFailure = null;
    if (retry?.key === key && retry.expiresAt > Date.now() && retry.current() && current()) {
      return browserDownload(retry.file, true);
    }
    const file = await prepare();
    if (!file || !current()) return "session_changed";
    const webApp = getTelegramWebApp();
    if (file.url.protocol === "https:" && isTelegramMiniApp() &&
        typeof webApp?.downloadFile === "function" &&
        (typeof webApp.isVersionAtLeast !== "function" || webApp.isVersionAtLeast("8.0"))) {
      return await new Promise<PreparedDownloadOutcome>((resolve, reject) => {
        let settled = false;
        const settle = (result: PreparedDownloadOutcome) => {
          if (settled) return;
          settled = true;
          window.clearTimeout(timer);
          resolve(result);
        };
        const timer = window.setTimeout(() => settle("unknown"), 120_000);
        try {
          webApp.downloadFile({ url: file.url.href, file_name: file.filename }, (accepted: unknown) => {
            settle(accepted === true ? "requested" : accepted === false ? "cancelled" : "unknown");
          });
        } catch {
          if (!settled) {
            settled = true;
            window.clearTimeout(timer);
            // Keep the capability in memory only, bound to the originating
            // scope/session. A subsequent explicit click may use it once.
            pendingNativeFailure = { key, file, current, expiresAt: Date.now() + 90_000 };
            reject(new Error("FILE_DOWNLOAD_NATIVE_FAILED"));
          }
        }
      });
    }
    return browserDownload(file, false);
  } finally {
    inFlight = false;
  }
}
