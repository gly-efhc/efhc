const scriptPromises = new Map<string, Promise<void>>();

type ScriptFailureStage = "script_error" | "timeout" | "missing_global" | "csp";
type ScriptLoadOptions = { timeoutMs?: number; isReady?: () => boolean };

class ProviderScriptLoadError extends Error {
  readonly sdkStage: ScriptFailureStage;

  constructor(stage: ScriptFailureStage) {
    super("SDK_LOAD_FAILED");
    this.name = "ProviderScriptLoadError";
    this.sdkStage = stage;
  }
}

export function loadProviderScript(
  src: string,
  attributes: Record<string, string> = {},
  options: ScriptLoadOptions = {},
): Promise<void> {
  const normalized = String(src || "").trim();
  if (!normalized || typeof document === "undefined") {
    return Promise.reject(new ProviderScriptLoadError("script_error"));
  }
  const attrKey = Object.entries(attributes)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, value]) => `${key}=${value}`)
    .join("&");
  const cacheKey = `${normalized}|${attrKey}`;
  const cached = scriptPromises.get(cacheKey);
  if (cached) return cached;

  const existing = Array.from(document.querySelectorAll<HTMLScriptElement>(
    "script[data-efhc-provider-src]",
  )).find(item => item.dataset.efhcProviderSrc === cacheKey);
  if (existing?.dataset.efhcLoaded === "1" && (!options.isReady || options.isReady())) {
    return Promise.resolve();
  }
  // An untracked or failed element cannot complete a new promise. Remove only
  // our exact matching provider element, never an unrelated script.
  existing?.remove();
  if (options.isReady?.()) return Promise.resolve();

  const script = document.createElement("script");
  script.async = true;
  script.src = normalized;
  script.dataset.efhcProviderSrc = cacheKey;
  for (const [name, value] of Object.entries(attributes)) {
    script.setAttribute(name, value);
  }

  let resolveLoad: () => void = () => {};
  let rejectLoad: (error: Error) => void = () => {};
  const promise = new Promise<void>((resolve, reject) => {
    resolveLoad = resolve;
    rejectLoad = reject;
  });
  scriptPromises.set(cacheKey, promise);

  let settled = false;
  let timer: number | undefined;
  let cspBlocked = false;
  const onPolicyViolation = (event: SecurityPolicyViolationEvent) => {
    if (!["script-src", "script-src-elem"].includes(event.effectiveDirective)) return;
    // Only the exact SDK URL, or its exact origin when browser redacts the
    // cross-origin blocked URI, may contribute this categorical diagnostic.
    if (event.blockedURI === normalized || event.blockedURI === new URL(normalized, document.baseURI).origin) {
      cspBlocked = true;
    }
  };
  const cleanup = () => {
    if (timer !== undefined) window.clearTimeout(timer);
    script.removeEventListener("load", onLoad);
    script.removeEventListener("error", onError);
    document.removeEventListener("securitypolicyviolation", onPolicyViolation);
  };
  const fail = (stage: ScriptFailureStage) => {
    if (settled) return;
    settled = true;
    cleanup();
    if (scriptPromises.get(cacheKey) === promise) scriptPromises.delete(cacheKey);
    script.remove();
    rejectLoad(new ProviderScriptLoadError(stage));
  };
  const onLoad = () => {
    if (settled) return;
    if (options.isReady && !options.isReady()) {
      fail("missing_global");
      return;
    }
    settled = true;
    cleanup();
    script.dataset.efhcLoaded = "1";
    // The loaded DOM element and SDK are authoritative, not an immortal promise.
    if (scriptPromises.get(cacheKey) === promise) scriptPromises.delete(cacheKey);
    resolveLoad();
  };
  const onError = () => fail(cspBlocked ? "csp" : "script_error");
  script.addEventListener("load", onLoad);
  script.addEventListener("error", onError);
  document.addEventListener("securitypolicyviolation", onPolicyViolation);
  // Every provider has a finite loader lease. AdsGram supplies its existing
  // stricter 8s deadline; other adapters retain their outer playback deadline.
  timer = window.setTimeout(() => fail(cspBlocked ? "csp" : "timeout"), options.timeoutMs ?? 15_000);
  try {
    document.head.appendChild(script);
  } catch {
    fail("script_error");
  }
  return promise;
}
