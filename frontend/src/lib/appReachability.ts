import { appBasePath } from "./appBasePath";

let inFlight: Promise<boolean> | null = null;

/** Only confirm a negative browser signal, once per event or explicit action.
 * The public build manifest already uses the service worker's network-only rule. */
export function probeAppReachability(): Promise<boolean> {
  if (inFlight) return inFlight;
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 3000);
  inFlight = fetch(`${appBasePath()}/pwa-build.json`, {
    cache: "no-store",
    credentials: "omit",
    signal: controller.signal,
  })
    // Any response confirms transport; a release error is not "no internet".
    .then(() => true, () => false)
    .finally(() => {
      window.clearTimeout(timeout);
      inFlight = null;
    });
  return inFlight;
}
