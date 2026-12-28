/** A stalled TEST API must finish as an operation error, never stall the UI.
 * The two Admin file routes build a bounded export before sending headers.
 * Keep the ordinary request timeout intact, matching only exact GET exports.
 */
export function demoRequestTimeoutMs(url: string, method = "GET"): number {
  const parsed = new URL(url, "https://invalid.example");
  const path = parsed.pathname;
  const operation = method.toUpperCase();
  if (operation === "POST" && path === "/api/profile/history/export-ticket") return 250_000;
  if (operation === "POST" && path === "/api/admin/logs/export-ticket" && parsed.searchParams.get("delivery") === "telegram") return 1_040_000;
  return (operation === "GET" && (
    path === "/api/admin/logs/export.csv" || path === "/api/admin/logs/export.xlsx"
  )) || (operation === "POST" && path === "/api/admin/logs/export-ticket")
    ? 930_000 : 15_000;
}
export async function demoFetch(url: string, options: RequestInit = {}): Promise<Response> {
  const controller = new AbortController();
  const abort = () => controller.abort(options.signal?.reason);
  options.signal?.addEventListener("abort", abort, { once: true });
  if (options.signal?.aborted) abort();
  const timer = setTimeout(() => {
    controller.abort(Object.assign(new Error("DEMO_API_TIMEOUT"), { name: "TimeoutError" }));
  }, demoRequestTimeoutMs(url, options.method));
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener("abort", abort);
  }
}
