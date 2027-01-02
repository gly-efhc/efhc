"""Exact separate AdsGram guard and telemetry overlay; no change to reward authority."""
import json
import threading
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series
from . import release_adsgram_csp_0007 as csp
from . import release_adsgram_sdk_0007 as sdk

PUBLIC_HEAD="05b28eb58e042066a09675bf21acdef08a69ed15"
PAGES_SHA="24d8f944d1e917c9069d6436162e0d34beeec20f"
TEST_BACKEND_SHA="925894d5992960d86739d8962c32b21fe5d6a807"
OWNER_ACCEPTANCE="Sentinel_97d6fde898c881919d4b309cd578c527"
OWNER_UAT="Sentinel_76433a95dc88819188a02a63e363767d"
BACKEND_IMAGE="sha256:80d3b9ac079e2d19fef6a01a3a6cf84da5efd14db5a55bf875e448c306320c73"
BACKEND_FILE_META=(999,999,0o600)
BACKEND_FILE_HASHES=("f6d8f34c61a3488e8a2c10d3d5ffdcc1da9399d0c795efd43beaf0683938badf",
                     "dcc150dd69631d11b511e86174e95f16ada0580e853c16584fd2a451ba1002db")
FRONTEND_IMAGE="sha256:d49858c0397e9672776c01f4c87d5816fb493eb8032108f45a029b00d654b08d"
CURRENT_PWA="b018e1a6010b3d07ba5cc783"
PATCHES={"frontend/src/lib/ads/loadScript.ts":"const scriptPromises = new Map<string, Promise<void>>();\n\ntype ScriptFailureStage = \"script_error\" | \"timeout\" | \"missing_global\" | \"csp\";\ntype ScriptLoadOptions = { timeoutMs?: number; isReady?: () => boolean };\n\nclass ProviderScriptLoadError extends Error {\n  readonly sdkStage: ScriptFailureStage;\n\n  constructor(stage: ScriptFailureStage) {\n    super(\"SDK_LOAD_FAILED\");\n    this.name = \"ProviderScriptLoadError\";\n    this.sdkStage = stage;\n  }\n}\n\nexport function loadProviderScript(\n  src: string,\n  attributes: Record<string, string> = {},\n  options: ScriptLoadOptions = {},\n): Promise<void> {\n  const normalized = String(src || \"\").trim();\n  if (!normalized || typeof document === \"undefined\") {\n    return Promise.reject(new ProviderScriptLoadError(\"script_error\"));\n  }\n  const attrKey = Object.entries(attributes)\n    .sort(([a], [b]) => a.localeCompare(b))\n    .map(([key, value]) => `${key}=${value}`)\n    .join(\"&\");\n  const cacheKey = `${normalized}|${attrKey}`;\n  const cached = scriptPromises.get(cacheKey);\n  if (cached) return cached;\n\n  const existing = Array.from(document.querySelectorAll<HTMLScriptElement>(\n    \"script[data-efhc-provider-src]\",\n  )).find(item => item.dataset.efhcProviderSrc === cacheKey);\n  if (existing?.dataset.efhcLoaded === \"1\" && (!options.isReady || options.isReady())) {\n    return Promise.resolve();\n  }\n  // An untracked or failed element cannot complete a new promise. Remove only\n  // our exact matching provider element, never an unrelated script.\n  existing?.remove();\n  if (options.isReady?.()) return Promise.resolve();\n\n  const script = document.createElement(\"script\");\n  script.async = true;\n  script.src = normalized;\n  script.dataset.efhcProviderSrc = cacheKey;\n  for (const [name, value] of Object.entries(attributes)) {\n    script.setAttribute(name, value);\n  }\n\n  let resolveLoad: () => void = () => {};\n  let rejectLoad: (error: Error) => void = () => {};\n  const promise = new Promise<void>((resolve, reject) => {\n    resolveLoad = resolve;\n    rejectLoad = reject;\n  });\n  scriptPromises.set(cacheKey, promise);\n\n  let settled = false;\n  let timer: number | undefined;\n  let cspBlocked = false;\n  const onPolicyViolation = (event: SecurityPolicyViolationEvent) => {\n    if (![\"script-src\", \"script-src-elem\"].includes(event.effectiveDirective)) return;\n    // Only the exact SDK URL, or its exact origin when browser redacts the\n    // cross-origin blocked URI, may contribute this categorical diagnostic.\n    if (event.blockedURI === normalized || event.blockedURI === new URL(normalized, document.baseURI).origin) {\n      cspBlocked = true;\n    }\n  };\n  const cleanup = () => {\n    if (timer !== undefined) window.clearTimeout(timer);\n    script.removeEventListener(\"load\", onLoad);\n    script.removeEventListener(\"error\", onError);\n    document.removeEventListener(\"securitypolicyviolation\", onPolicyViolation);\n  };\n  const fail = (stage: ScriptFailureStage) => {\n    if (settled) return;\n    settled = true;\n    cleanup();\n    if (scriptPromises.get(cacheKey) === promise) scriptPromises.delete(cacheKey);\n    script.remove();\n    rejectLoad(new ProviderScriptLoadError(stage));\n  };\n  const onLoad = () => {\n    if (settled) return;\n    if (options.isReady && !options.isReady()) {\n      fail(\"missing_global\");\n      return;\n    }\n    settled = true;\n    cleanup();\n    script.dataset.efhcLoaded = \"1\";\n    // The loaded DOM element and SDK are authoritative, not an immortal promise.\n    if (scriptPromises.get(cacheKey) === promise) scriptPromises.delete(cacheKey);\n    resolveLoad();\n  };\n  const onError = () => fail(cspBlocked ? \"csp\" : \"script_error\");\n  script.addEventListener(\"load\", onLoad);\n  script.addEventListener(\"error\", onError);\n  document.addEventListener(\"securitypolicyviolation\", onPolicyViolation);\n  // Every provider has a finite loader lease. AdsGram supplies its existing\n  // stricter 8s deadline; other adapters retain their outer playback deadline.\n  timer = window.setTimeout(() => fail(cspBlocked ? \"csp\" : \"timeout\"), options.timeoutMs ?? 15_000);\n  try {\n    document.head.appendChild(script);\n  } catch {\n    fail(\"script_error\");\n  }\n  return promise;\n}\n","frontend/src/lib/ads/providers/adsgram.ts":"import { loadProviderScript } from \"../loadScript\";\nimport type { AdProviderClientAdapter, AdsSdkLifecycle, ProviderShowResult } from \"../types\";\n\ntype AdsGramResult = { done: boolean; error: boolean; state?: string; description?: string };\ntype AdsGramEvent = \"onTooLongSession\" | \"onNonStopShow\" | \"onBannerNotFound\" | \"onStart\" | \"onError\" | \"onSkip\" | \"onReward\";\n\ndeclare global {\n  interface Window {\n    Adsgram?: {\n      init(args: { blockId: string; debug?: boolean }): {\n        show(): Promise<AdsGramResult>;\n        destroy(): void;\n        addEventListener(event: AdsGramEvent, callback: () => void): void;\n        removeEventListener(event: AdsGramEvent, callback: () => void): void;\n      };\n    };\n  }\n}\n\nconst ADSGRAM_SDK = \"https://sad.adsgram.ai/js/sad.min.js\";\n\nasync function adsgramDeadline<T>(\n  promise: Promise<T>, ms: number, code: string, onTimeout?: () => void,\n): Promise<T> {\n  let timer: number | undefined;\n  try {\n    return await Promise.race([\n      promise,\n      new Promise<T>((_resolve, reject) => {\n        timer = window.setTimeout(() => {\n          reject(new Error(code));\n          try { onTimeout?.(); } catch { /* SDK cleanup cannot alter the result. */ }\n        }, ms);\n      }),\n    ]);\n  } finally {\n    if (timer !== undefined) window.clearTimeout(timer);\n  }\n}\n\nexport const adsgramClientAdapter: AdProviderClientAdapter = {\n  code: \"adsgram\",\n  async show(publicConfig, onLifecycle): Promise<ProviderShowResult> {\n    const blockId = String(publicConfig.block_id || \"\").trim();\n    if (!blockId) throw new Error(\"NOT_CONFIGURED\");\n    await loadProviderScript(ADSGRAM_SDK, {}, {\n      timeoutMs: 8_000,\n      isReady: () => typeof window.Adsgram?.init === \"function\",\n    });\n    if (!window.Adsgram?.init) throw new Error(\"SDK_LOAD_FAILED\");\n    const controller = window.Adsgram.init({\n      blockId,\n      debug: Boolean(publicConfig.debug),\n    });\n    const startedAt = Date.now();\n    let firstFrame = false, errorEvent = false, mediaCspBlocked = false;\n    let skipEvent = false, rewardEvent = false;\n    let sdkResult: Partial<AdsGramResult> | null = null;\n    let finalLifecycle: AdsSdkLifecycle | undefined;\n    const onMediaViolation = (event: SecurityPolicyViolationEvent) => {\n      if (event.effectiveDirective === \"media-src\" && event.disposition === \"enforce\") {\n        mediaCspBlocked = true;\n      }\n    };\n    const lifecycle = (): AdsSdkLifecycle => ({\n      source: \"adsgram_sdk\",\n      elapsed_ms: Math.max(0, Math.min(180_000, Date.now() - startedAt)),\n      started: firstFrame, sdk_error_event: errorEvent, media_csp_blocked: mediaCspBlocked,\n      sdk_skip_event: skipEvent, sdk_reward_event: rewardEvent,\n      state: sdkResult?.state === \"load\" || sdkResult?.state === \"render\" ||\n        sdkResult?.state === \"playing\" || sdkResult?.state === \"destroy\" ? sdkResult.state : null,\n      done: typeof sdkResult?.done === \"boolean\" ? sdkResult.done : null,\n      error: typeof sdkResult?.error === \"boolean\" ? sdkResult.error : null,\n    });\n    // These official events replace the SDK's default Telegram alert. \n    // Start/error/skip/reward listeners are diagnostic only; the official show promise remains the only SDK result used.\n    let rejectSdkEvent: (error: Error) => void = () => {};\n    const sdkEvent = new Promise<never>((_resolve, reject) => { rejectSdkEvent = reject; });\n    const events: [AdsGramEvent, () => void][] = [\n      [\"onTooLongSession\", () => rejectSdkEvent(new Error(\"PROVIDER_SESSION_EXPIRED\"))],\n      [\"onNonStopShow\", () => rejectSdkEvent(new Error(\"PROVIDER_COOLDOWN\"))],\n      [\"onBannerNotFound\", () => rejectSdkEvent(new Error(\"NO_FILL\"))],\n      [\"onStart\", () => { firstFrame = true; }],\n      [\"onError\", () => { errorEvent = true; }],\n      [\"onSkip\", () => { skipEvent = true; }],\n      [\"onReward\", () => { rewardEvent = true; }],\n    ];\n    let result: AdsGramResult;\n    try {\n      if (typeof document !== \"undefined\") document.addEventListener(\"securitypolicyviolation\", onMediaViolation);\n      for (const [event, handler] of events) controller.addEventListener(event, handler);\n      result = await adsgramDeadline(\n        Promise.race([controller.show(), sdkEvent]), 180_000, \"PLAYBACK_TIMEOUT\", () => controller.destroy(),\n      );\n      sdkResult = result;\n    } catch (error: unknown) {\n      if (error && typeof error === \"object\") sdkResult = error as Partial<AdsGramResult>;\n      if (error instanceof Error && [\"PLAYBACK_TIMEOUT\", \"PROVIDER_SESSION_EXPIRED\", \"PROVIDER_COOLDOWN\", \"NO_FILL\"].includes(error.message)) throw error;\n      const failure = error as Partial<AdsGramResult> | null;\n      if (failure?.done === false && failure.error === false) throw new Error(\"USER_SKIPPED\");\n      if (failure?.state === \"load\") throw new Error(\"PROVIDER_ERROR\");\n      throw new Error(\"PLAYBACK_FAILED\");\n    } finally {\n      if (typeof document !== \"undefined\") document.removeEventListener(\"securitypolicyviolation\", onMediaViolation);\n      for (const [event, handler] of events) {\n        try { controller.removeEventListener(event, handler); } catch { /* Diagnostic cleanup cannot change SDK outcome. */ }\n      }\n      finalLifecycle = lifecycle();\n      try { onLifecycle?.(finalLifecycle); } catch { /* Diagnostic callback cannot change SDK outcome. */ }\n    }\n    if (result?.done !== true || result.error !== false) {\n      throw new Error(result?.error === false ? \"USER_SKIPPED\" : \"PLAYBACK_FAILED\");\n    }\n    return {\n      completed: true,\n      shown: true,\n      payload: { done: true, shown: true, error: false, sdk_lifecycle: finalLifecycle },\n    };\n  },\n};\n","frontend/src/lib/ads/AdManager.ts":"import { ApiError, apiRequest } from \"../api\";\nimport { cmp8 } from \"../format\";\nimport { holdPwaActivationDuringAd } from \"../pwaUpdateRequest\";\nimport { getClientAdProvider } from \"./providers\";\nimport type {\n  AdRunPhase,\n  AdRunResult,\n  AdSessionState,\n  AdsSdkLifecycle,\n  NormalizedAdError,\n  ProviderShowResult,\n} from \"./types\";\n\nconst KNOWN_ERRORS = new Set<NormalizedAdError>([\n  \"NO_FILL\",\n  \"NOT_CONFIGURED\",\n  \"DISABLED\",\n  \"NOT_SUPPORTED\",\n  \"GEO_NOT_SUPPORTED\",\n  \"LANG_NOT_SUPPORTED\",\n  \"SDK_LOAD_FAILED\",\n  \"TIMEOUT\",\n  \"PLAYBACK_TIMEOUT\",\n  \"PLAYBACK_FAILED\",\n  \"USER_SKIPPED\",\n  \"PROVIDER_ERROR\",\n  \"VERIFICATION_FAILED\",\n  \"DAILY_LIMIT_REACHED\",\n  \"SESSION_EXPIRED\",\n  \"PROVIDER_SESSION_EXPIRED\",\n  \"PROVIDER_COOLDOWN\",\n  \"REWARD_NOT_ALLOWED\",\n]);\n\nexport class AdManagerClientError extends Error {\n  code: NormalizedAdError;\n  session?: AdSessionState;\n\n  constructor(code: NormalizedAdError, session?: AdSessionState) {\n    super(code);\n    this.name = \"AdManagerClientError\";\n    this.code = code;\n    this.session = session;\n  }\n}\n\nfunction normalizedError(error: unknown): NormalizedAdError {\n  if (error instanceof AdManagerClientError) return error.code;\n  let raw = \"\";\n  if (error instanceof ApiError) {\n    const payload = error.payload as { detail?: unknown } | undefined;\n    raw = String(error.code || payload?.detail || \"\");\n  } else if (error instanceof Error) {\n    raw = error.message;\n  }\n  const code = raw.trim().toUpperCase() as NormalizedAdError;\n  return KNOWN_ERRORS.has(code) ? code : \"PROVIDER_ERROR\";\n}\n\nfunction headers(appLanguage: string): Record<string, string> {\n  return {\n    \"X-App-Language\": String(appLanguage || \"en\"),\n    \"X-EFHC-Platform\": \"telegram-miniapp\",\n  };\n}\n\nasync function createSession(\n  taskCode: string,\n  appLanguage: string,\n): Promise<AdSessionState> {\n  return await apiRequest<AdSessionState>(\"/ads/session\", \"POST\", {\n    headers: headers(appLanguage),\n    body: { task_code: taskCode },\n  });\n}\n\nasync function clientTelemetry(\n  session: AdSessionState,\n  eventType: \"ad_requested\" | \"preload_started\" | \"preload_success\" | \"preload_failed\" | \"client_failure\",\n  metadata: Record<string, unknown> = {},\n): Promise<void> {\n  try {\n    await apiRequest(\n      `/ads/session/${encodeURIComponent(session.session_id)}/event`,\n      \"POST\",\n      { body: { event_type: eventType, metadata } },\n    );\n  } catch {\n    // Telemetry не имеет права ломать показ или reward flow.\n  }\n}\n\nasync function markShown(session: AdSessionState): Promise<AdSessionState> {\n  return await apiRequest<AdSessionState>(\n    `/ads/session/${encodeURIComponent(session.session_id)}/shown`,\n    \"POST\",\n  );\n}\n\nasync function clientComplete(\n  session: AdSessionState,\n  result: ProviderShowResult,\n): Promise<AdSessionState> {\n  return await apiRequest<AdSessionState>(\n    `/ads/session/${encodeURIComponent(session.session_id)}/client-complete`,\n    \"POST\",\n    {\n      body: {\n        payload: {\n          shown: result.shown !== false,\n          completed: result.completed,\n          ...(result.payload || {}),\n        },\n      },\n    },\n  );\n}\n\nasync function getSession(session: AdSessionState): Promise<AdSessionState> {\n  return await apiRequest<AdSessionState>(\n    `/ads/session/${encodeURIComponent(session.session_id)}`,\n    \"GET\",\n  );\n}\n\nasync function waitForServerVerification(\n  initial: AdSessionState,\n  onPhase?: (phase: AdRunPhase) => void,\n): Promise<AdSessionState> {\n  let current = initial;\n  const deadline = Date.now() + 30_000;\n  onPhase?.(\"verifying\");\n  while (Date.now() < deadline) {\n    if (current.rewarded || [\"failed\", \"fraud_rejected\", \"expired\", \"no_fill\"].includes(current.status)) {\n      return current;\n    }\n    await new Promise((resolve) => window.setTimeout(resolve, 1500));\n    current = await getSession(current);\n  }\n  return current;\n}\n\nfunction noFill(session: AdSessionState): boolean {\n  return session.status === \"no_fill\" || session.failure_code === \"NO_FILL\";\n}\n\nasync function withProviderTimeout<T>(promise: Promise<T>, seconds: unknown): Promise<T> {\n  const timeoutMs = Math.max(1_000, Number(seconds || 8) * 1_000);\n  let timer: number | undefined;\n  try {\n    return await Promise.race([\n      promise,\n      new Promise<T>((_resolve, reject) => {\n        timer = window.setTimeout(() => reject(new Error(\"TIMEOUT\")), timeoutMs);\n      }),\n    ]);\n  } finally {\n    if (timer !== undefined) window.clearTimeout(timer);\n  }\n}\n\nexport class AdManager {\n  static async runRewardedAd(args: {\n    taskCode: string;\n    appLanguage: string;\n    onPhase?: (phase: AdRunPhase) => void;\n    requireZeroReward?: boolean;\n  }): Promise<AdRunResult> {\n    const releaseAdHold = holdPwaActivationDuringAd();\n    try {\n      args.onPhase?.(\"loading\");\n      let session: AdSessionState;\n      try {\n        session = await createSession(args.taskCode, args.appLanguage);\n      } catch (error) {\n        const code = normalizedError(error);\n        args.onPhase?.(code === \"DAILY_LIMIT_REACHED\" ? \"daily_limit\" : \"failed\");\n        throw new AdManagerClientError(code);\n      }\n\n      if (args.requireZeroReward && cmp8(session.reward_efhcb, \"0.00000000\") !== 0) {\n        args.onPhase?.(\"failed\");\n        throw new AdManagerClientError(\"REWARD_NOT_ALLOWED\", session);\n      }\n\n      if (noFill(session) || !session.provider?.code) {\n        args.onPhase?.(\"no_fill\");\n        throw new AdManagerClientError(\"NO_FILL\", session);\n      }\n      const adapter = getClientAdProvider(session.provider.code);\n      const publicConfig = session.provider.public_config || {};\n      let result: ProviderShowResult;\n      let sdkLifecycle: AdsSdkLifecycle | undefined;\n      if (publicConfig.preload === true) await clientTelemetry(session, \"preload_started\");\n      try {\n        args.onPhase?.(\"viewing\");\n        result = adapter.code === \"adsgram\"\n          ? await adapter.show(publicConfig, value => { sdkLifecycle = value; })\n          : await withProviderTimeout(adapter.show(publicConfig), publicConfig.efhc_timeout_sec);\n        if (publicConfig.preload === true) await clientTelemetry(session, \"preload_success\");\n      } catch (error) {\n        const code = normalizedError(error);\n        // One assigned provider per task. Client failures are diagnostic only.\n        const sdkStage = error instanceof Error && \"sdkStage\" in error\n          && typeof error.sdkStage === \"string\"\n          && [\"script_error\", \"timeout\", \"missing_global\", \"csp\"].includes(error.sdkStage)\n          ? error.sdkStage : undefined;\n        void clientTelemetry(session, \"client_failure\", {\n          reason: code, ...(code === \"SDK_LOAD_FAILED\" && sdkStage ? { sdk_stage: sdkStage } : {}),\n          ...(sdkLifecycle ? { sdk_lifecycle: sdkLifecycle } : {}),\n        });\n        args.onPhase?.(code === \"NO_FILL\" ? \"no_fill\" : \"failed\");\n        throw new AdManagerClientError(code, session);\n      }\n      if (result.noFill || result.skipped || !result.completed) {\n        const code = result.noFill ? \"NO_FILL\" : \"USER_SKIPPED\";\n        void clientTelemetry(session, \"client_failure\", { reason: code, ...(sdkLifecycle ? { sdk_lifecycle: sdkLifecycle } : {}) });\n        throw new AdManagerClientError(code, session);\n      }\n\n      if (result.shown !== false) {\n        session = await markShown(session);\n      }\n      args.onPhase?.(\"verifying\");\n      try {\n        session = await clientComplete(session, result);\n      } catch (error) {\n        const code = normalizedError(error);\n        throw new AdManagerClientError(code, session);\n      }\n\n      if (!session.rewarded && session.verification_level === \"B\") {\n        session = await waitForServerVerification(session, args.onPhase);\n      }\n      if (session.rewarded) {\n        args.onPhase?.(\"rewarded\");\n      } else if (session.status === \"no_fill\") {\n        args.onPhase?.(\"no_fill\");\n      } else if ([\"failed\", \"fraud_rejected\", \"expired\"].includes(session.status)) {\n        args.onPhase?.(\"failed\");\n      }\n      return { session, rewardEfhcb: session.reward_efhcb };\n    } finally {\n      releaseAdHold();\n    }\n  }\n}\n\nexport function adManagerErrorCode(error: unknown): NormalizedAdError {\n  return normalizedError(error);\n}\n","frontend/src/lib/ads/types.ts":"export type NormalizedAdError =\n  | \"NO_FILL\"\n  | \"NOT_CONFIGURED\"\n  | \"DISABLED\"\n  | \"NOT_SUPPORTED\"\n  | \"GEO_NOT_SUPPORTED\"\n  | \"LANG_NOT_SUPPORTED\"\n  | \"SDK_LOAD_FAILED\"\n  | \"TIMEOUT\"\n  | \"PLAYBACK_TIMEOUT\"\n  | \"PLAYBACK_FAILED\"\n  | \"USER_SKIPPED\"\n  | \"PROVIDER_ERROR\"\n  | \"VERIFICATION_FAILED\"\n  | \"DAILY_LIMIT_REACHED\"\n  | \"SESSION_EXPIRED\"\n  | \"PROVIDER_SESSION_EXPIRED\"\n  | \"PROVIDER_COOLDOWN\"\n  | \"REWARD_NOT_ALLOWED\";\n\nexport type AdSessionState = {\n  session_id: string;\n  task_code: string;\n  status: string;\n  primary_provider: string | null;\n  actual_provider: string | null;\n  provider: {\n    code: string;\n    public_config: Record<string, unknown>;\n  } | null;\n  reward_efhcb: string;\n  expires_at: string;\n  failure_code: string | null;\n  fallback_count: number;\n  verification_level: string | null;\n  estimated_revenue_usd: string | null;\n  actual_revenue_usd: string | null;\n  rewarded: boolean;\n  test_mode: boolean;\n};\n\nexport type AdsSdkLifecycle = {\n  source: \"adsgram_sdk\"; elapsed_ms: number; started: boolean; sdk_error_event: boolean;\n  media_csp_blocked: boolean; sdk_skip_event: boolean; sdk_reward_event: boolean;\n  state: \"load\" | \"render\" | \"playing\" | \"destroy\" | null;\n  done: boolean | null; error: boolean | null;\n};\n\nexport type ProviderShowResult = {\n  completed: boolean;\n  shown?: boolean;\n  noFill?: boolean;\n  skipped?: boolean;\n  payload?: Record<string, unknown>;\n};\n\nexport type AdProviderClientAdapter = {\n  code: string;\n  show(publicConfig: Record<string, unknown>, onLifecycle?: (value: AdsSdkLifecycle) => void): Promise<ProviderShowResult>;\n};\n\nexport type AdRunPhase =\n  | \"loading\"\n  | \"viewing\"\n  | \"verifying\"\n  | \"rewarded\"\n  | \"no_fill\"\n  | \"daily_limit\"\n  | \"failed\";\n\nexport type AdRunResult = {\n  session: AdSessionState;\n  rewardEfhcb: string;\n};\n","frontend/src/lib/pwaUpdateRequest.ts":"import { appBasePath } from \"./appBasePath\";\n\nconst MIN_AUTOMATIC_CHECK_INTERVAL = 20_000;\nconst REGISTRATION_READY_WAIT = 2_000;\nconst MAINTENANCE_HOLD_LIMIT = 12_000;\n\nlet lastAutomaticCheck = Number.NEGATIVE_INFINITY;\nlet inFlight: Promise<void> | null = null;\nlet startedOffline = false;\nlet trailingWake: ReturnType<typeof setTimeout> | undefined;\nconst maintenanceHolds = new Set<symbol>();\nconst activeAdHolds = new Set<symbol>();\n\n// An official rewarded flow owns its hold until its existing SDK/API path\n// settles. A short maintenance timeout must not interrupt a long video.\nexport function holdPwaActivationDuringAd(): () => void {\n  const hold = Symbol();\n  activeAdHolds.add(hold);\n  return () => { activeAdHolds.delete(hold); };\n}\nexport function isPwaAdActive(): boolean { return activeAdHolds.size !== 0; }\n// In-memory notification only: Serwist still owns every cached response.\nlet publicCacheRevision = 0;\nexport function notePwaPublicCacheCleared(): void { publicCacheRevision += 1; }\nexport function getPwaPublicCacheRevision(): number { return publicCacheRevision; }\n\n/** Same-document safety while emergency cleanup receives its reply and\n * clears display snapshots. The deadline prevents an unbounded reload veto. */\nexport function holdPwaActivationDuringMaintenance(): () => void {\n  const hold = Symbol();\n  maintenanceHolds.add(hold);\n  const timeout = setTimeout(() => {maintenanceHolds.delete(hold);}, MAINTENANCE_HOLD_LIMIT);\n  return () => {\n    clearTimeout(timeout);\n    maintenanceHolds.delete(hold);\n  };\n}\n\nexport function isPwaMaintenancePending(): boolean {\n  return maintenanceHolds.size > 0;\n}\n\nfunction cancelTrailingWake() {\n  if (trailingWake !== undefined) clearTimeout(trailingWake);\n  trailingWake = undefined;\n}\n\nasync function readyWithin(\n  container: ServiceWorkerContainer,\n): Promise<ServiceWorkerRegistration | undefined> {\n  let timeout: ReturnType<typeof setTimeout> | undefined;\n  try {\n    return await Promise.race([\n      container.ready,\n      new Promise<undefined>(resolve => {\n        timeout = setTimeout(() => resolve(undefined), REGISTRATION_READY_WAIT);\n      }),\n    ]);\n  } finally {\n    if (timeout !== undefined) clearTimeout(timeout);\n  }\n}\n\n/**\n * Discover a successor for the app's existing native service-worker scope.\n * This never controls activation, reload, registration or application data.\n */\nexport function requestPwaUpdate({ force = false } = {}): Promise<void> {\n  if (typeof window === \"undefined\" || !window.isSecureContext ||\n      !navigator.serviceWorker) return Promise.resolve();\n  const online = navigator.onLine;\n  if (!force && (!online || document.visibilityState !== \"visible\")) {\n    return Promise.resolve();\n  }\n  if (inFlight) {\n    // The online event must not be swallowed by an explicit offline attempt.\n    if (!force && online && startedOffline) {\n      return inFlight.then(() => requestPwaUpdate());\n    }\n    return inFlight;\n  }\n  const elapsed = Date.now() - lastAutomaticCheck;\n  if (!force && elapsed >= 0 && elapsed < MIN_AUTOMATIC_CHECK_INTERVAL) {\n    // Do not lose a genuine return immediately following an earlier check.\n    // Multiple signals share one bounded trailing update, still foreground-only.\n    if (trailingWake === undefined) {\n      trailingWake = setTimeout(() => {\n        trailingWake = undefined;\n        void requestPwaUpdate();\n      }, MIN_AUTOMATIC_CHECK_INTERVAL - elapsed);\n    }\n    return Promise.resolve();\n  }\n\n  if (!force) cancelTrailingWake();\n  startedOffline = !online;\n  if (startedOffline) {\n    lastAutomaticCheck = Number.NEGATIVE_INFINITY;\n    cancelTrailingWake();\n  }\n  const operation: Promise<void> = (async () => {\n    const container = navigator.serviceWorker;\n    const scope = new URL(`${appBasePath() || \"\"}/`, window.location.origin).href;\n    const script = new URL(\"sw.js\", scope).href;\n    const known = await container.getRegistration(scope);\n    const registration = known ?? (force ? await readyWithin(container) : undefined);\n    if (registration?.scope !== scope) return;\n    const worker = registration.active ?? registration.waiting ?? registration.installing;\n    if (worker?.scriptURL !== script) return;\n\n    if (!force) lastAutomaticCheck = Date.now();\n    await registration.update();\n  })().catch(() => {\n    // The browser can reject when offline, or can retry on the next wake.\n    // The result of cache maintenance is reported separately.\n  }).finally(() => {\n    if (inFlight === operation) {\n      inFlight = null;\n      startedOffline = false;\n    }\n  });\n  inFlight = operation;\n  return operation;\n}\n","backend/app/integrations/ads/adsgram.py":"(\n    'AdsGram Mini App Rewarded adapter по официальному '\n    '``Adsgram.init/show``.'\n)\n\nfrom __future__ import annotations\n\nfrom typing import Any\n\nfrom app.contracts.ads_provider_contract import ProviderRuntimeConfig\nfrom app.integrations.ads.base import (\n    AdContext,\n    ProviderPreparation,\n    ProviderVerification,\n)\nfrom app.integrations.ads.common import (\n    basic_eligibility,\n    normalized_provider_error,\n)\n\ndef sanitize_adsgram_lifecycle(value: object) -> dict[str, Any] | None:\n    \"\"\"Diagnostic categories only; never evidence of completion or reward.\"\"\"\n    if not isinstance(value, dict) or value.get(\"source\") != \"adsgram_sdk\":\n        return None\n    duration = value.get(\"elapsed_ms\")\n    if type(duration) is not int or not 0 <= duration <= 180_000:\n        return None\n    flags = (\"started\", \"sdk_error_event\", \"media_csp_blocked\", \"sdk_skip_event\", \"sdk_reward_event\")\n    if any(type(value.get(key)) is not bool for key in flags):\n        return None\n    state = value.get(\"state\")\n    if state not in (None, \"load\", \"render\", \"playing\", \"destroy\"):\n        return None\n    if any(value.get(key) is not None and type(value.get(key)) is not bool for key in (\"done\", \"error\")):\n        return None\n    return {\n        \"source\": \"adsgram_sdk\", \"elapsed_ms\": duration,\n        **{key: value[key] for key in flags}, \"state\": state,\n        \"done\": value.get(\"done\"), \"error\": value.get(\"error\"),\n    }\n\n\nclass AdsGramAdapter:\n    code = \"adsgram\"\n\n    def is_configured(self, config: ProviderRuntimeConfig) -> bool:\n        return bool(config.is_configured())\n\n    def is_eligible(\n        self,\n        config: ProviderRuntimeConfig,\n        context: AdContext,\n        *,\n        surface: str = \"miniapp\",\n    ) -> tuple[bool, str | None]:\n        eligible, reason = basic_eligibility(\n            config, context, surface=surface\n        )\n        return bool(eligible), str(\n            reason\n        ) if reason is not None else None\n\n    async def prepare(\n        self,\n        config: ProviderRuntimeConfig,\n        context: AdContext,\n        *,\n        session_id: str,\n        task_code: str,\n        placement: str | None = None,\n        required_format: str = \"rewarded\",\n    ) -> ProviderPreparation:\n        _ = context, task_code, required_format\n        return ProviderPreparation(\n            provider=self.code,\n            provider_ref=session_id,\n            public_config={\n                \"adapter\": \"adsgram\",\n                \"format\": \"rewarded\",\n                \"block_id\": str(\n                    placement or config.public[\"reward_block_id\"]\n                ),\n                \"debug\": bool(context.test_mode),\n            },\n        )\n\n    async def verify_callback(\n        self,\n        config: ProviderRuntimeConfig,\n        payload: dict[str, Any],\n        *,\n        session_id: str,\n    ) -> ProviderVerification:\n        _ = config\n        # AdsGram Rewarded SDK разрешает reward после resolved show().\n        # Это\n        # LEVEL C: завершение SDK + серверное доказательство EFHC\n        # ad_session и владельца.\n        completed = bool(payload.get(\"done\", False)) and not bool(\n            payload.get(\"error\", False)\n        )\n        event_id = str(\n            payload.get(\"event_id\") or f\"adsgram-client:{session_id}\"\n        )\n        lifecycle = sanitize_adsgram_lifecycle(payload.get(\"sdk_lifecycle\"))\n        return ProviderVerification(\n            provider=self.code,\n            provider_event_id=event_id,\n            verified=completed,\n            completed=completed,\n            valued=None,\n            metadata={\n                \"source\": \"sdk_completion\",\n                **({\"sdk_lifecycle\": lifecycle} if lifecycle is not None else {}),\n            },\n        )\n\n    def normalize_error(self, error: object) -> str:\n        return str(normalized_provider_error(error))\n"}
OLD_BLOBS={
 "frontend/src/lib/ads/loadScript.ts":"d96d34dc0655c01d5f0058e522cbd45d19e4e7c1",
 "frontend/src/lib/ads/providers/adsgram.ts":"3948ad79f4e1f96328172cc986d5be4e0ca743a4",
 "frontend/src/lib/ads/AdManager.ts":"708b642c94db456b46c857b13255bac8a479616b",
 "frontend/src/lib/ads/types.ts":"3ab20238f5007f490dc6c7e98421c38e20565744",
 "frontend/src/lib/pwaUpdateRequest.ts":"2aea58060d546ba715fbcf7e82d983c361e1abff",
 "frontend/src/components/PwaRuntimeStatus.tsx":"522a107227701c3a1f68a9eeb046eb9b36c0cd10",
 "backend/app/integrations/ads/adsgram.py":"38f21e46aed93f604525188fa8754ae70df91001",
 "backend/app/services/ads/ad_manager.py":"146a1b2abc79daac2c2194d3aa6183f4eafdc718",
}
NEW_BLOBS={
 "frontend/src/lib/ads/loadScript.ts":"044ad0d6a89ba1448baea32e7aeb40ce1cdb4860",
 "frontend/src/lib/ads/providers/adsgram.ts":"11ce7f556990452c09b729275fa831c4fe527d5c",
 "frontend/src/lib/ads/AdManager.ts":"b94bd1259b19386e3d31d539e118376f6cc8410d",
 "frontend/src/lib/ads/types.ts":"4077b8fc932b8faeb7d5a3bd861cbd2d411d34e1",
 "frontend/src/lib/pwaUpdateRequest.ts":"867ae8501b0192d8f58175361ed036a62df45ecd",
 "backend/app/integrations/ads/adsgram.py":"8cc0363f428b6e22fac0e0ccfd213a758aa0067f",
}
def authorize(raw,approval):
    if not OWNER_ACCEPTANCE or not BACKEND_IMAGE or approval!=OWNER_ACCEPTANCE:
        raise ValueError("OWNER UAT and actual backend pin required")
    if json.loads(raw)!={"public_head":PUBLIC_HEAD,"pages_build_sha":PAGES_SHA,
        "test_backend_sha":TEST_BACKEND_SHA,"native_pass":True,"test_publication_verified":True,
        "test_lifecycle_verified":True,"owner_uat":OWNER_UAT,"owner_acceptance":OWNER_ACCEPTANCE}:
        raise ValueError("exact accepted TEST proof")

REMOTE=r'''
GUARD_RECEIPT=root/("adsgram-guard-"+C["series"]+"-"+PUBLIC_HEAD[:12]+".json")
CURRENT_SDK_RECEIPT=root/("adsgram-sdk-"+C["series"]+"-"+PREVIOUS_HEAD[:12]+".json")
ROLLBACK_TAG="efhc-frontend:adsgram-guard-pre-"+PUBLIC_HEAD[:12]
CANDIDATE_TAG="efhc-frontend:adsgram-guard-"+PUBLIC_HEAD[:12]
BACKEND_CANONICAL="efhc-backend:"+C["source_sha"]
BACKEND_ROLLBACK="efhc-backend:adsgram-guard-pre-"+PUBLIC_HEAD[:12]
BACKEND_CANDIDATE="efhc-backend:adsgram-guard-"+PUBLIC_HEAD[:12]
SDK_RECEIPT=GUARD_RECEIPT
BACKEND_PATHS=("backend/app/integrations/ads/adsgram.py","backend/app/services/ads/ad_manager.py")
PWA_PATH="frontend/src/components/PwaRuntimeStatus.tsx"
def git_blob(raw):
    return hashlib.sha1(("blob "+str(len(raw))).encode()+b"\0"+raw).hexdigest()
def exact_replace(raw,old,new):
    if raw.count(old)!=1:raise ValueError("exact source hunk")
    changed=raw.replace(old,new)
    if changed.replace(new,old)!=raw:raise ValueError("source hunk reversibility")
    return changed
def patch_pwa(raw):
    raw=exact_replace(raw,b"getPwaPublicCacheRevision, isPwaMaintenancePending, requestPwaUpdate",
        b"getPwaPublicCacheRevision, isPwaAdActive, isPwaMaintenancePending, requestPwaUpdate")
    return exact_replace(raw,b"const safeForMaintenance = () => !disposed &&",
        b"const safeForMaintenance = () => !disposed && !isPwaAdActive() &&")
def patch_manager(raw):
    if b"ADS_TEST_SDK_REWARD_ENABLED" in raw or b"adsgram_sdk_genesis_test" in raw:
        raise ValueError("TEST authority in RELEASE")
    raw=exact_replace(raw,b"from app.integrations.ads.base import AdContext, ProviderVerification",
        b"from app.integrations.ads.adsgram import sanitize_adsgram_lifecycle\nfrom app.integrations.ads.base import AdContext, ProviderVerification")
    old=b"""    await _append_event(
        db,
        session,
        normalized,
        provider=session.actual_provider,
        metadata=metadata,
    )"""
    new=b"""    diagnostic = dict(metadata or {})
    lifecycle = diagnostic.pop("sdk_lifecycle", None)
    if session.actual_provider == "adsgram":
        clean = sanitize_adsgram_lifecycle(lifecycle)
        if clean is not None:
            diagnostic["sdk_lifecycle"] = clean
    await _append_event(
        db,
        session,
        normalized,
        provider=session.actual_provider,
        metadata=diagnostic,
    )"""
    return exact_replace(raw,old,new)
def patch_source(extracted):
    for relative,expected in OLD_BLOBS.items():
        path=extracted/relative
        if blob(path)!=expected:raise ValueError("signed source predecessor")
        if relative==PWA_PATH:
            raw=patch_pwa(path.read_bytes())
        elif relative==BACKEND_PATHS[1]:
            raw=patch_manager(path.read_bytes())
        else:
            raw=PATCHES[relative].encode("utf8")
            if git_blob(raw)!=NEW_BLOBS[relative]:raise ValueError("qualified source blob")
        path.write_bytes(raw)
    config=extracted/"frontend/next.config.js";config.write_bytes(patch_config(config.read_bytes()))
    if blob(extracted/"frontend/package-lock.json")!=LOCK_BLOB or blob(extracted/"frontend/package.json")!=PACKAGE_BLOB:
        raise ValueError("unchanged package dependencies")
def guard_predecessor():
    active,env,project=layout();baseline,volume=containers(project)
    safe(CURRENT_SDK_RECEIPT);record=read_metadata(CURRENT_SDK_RECEIPT)
    if (record.get("status")!="SUCCESS" or record.get("source")!=C["source_sha"] or record.get("candidate_image")!=FRONTEND_IMAGE
        or record.get("new_pwa")!=CURRENT_PWA or baseline["frontend"]["image"]!=FRONTEND_IMAGE
        or image_id(CANONICAL_TAG)!=FRONTEND_IMAGE or live_csp()!=CSP_AFTER or current_compiled(baseline["frontend"]["id"])!=CSP_AFTER
        or compose_config_status(active,env,project,legacy=False)!="OK"):
        raise ValueError("exact current signed SDK overlay")
    backend=baseline["backend"]["image"]
    if baseline["scheduler"]["image"]!=backend or image_id(BACKEND_CANONICAL)!=backend:
        raise ValueError("backend/scheduler image divergence before overlay")
    if BACKEND_IMAGE is not None and backend!=BACKEND_IMAGE:raise ValueError("actual pinned backend image")
    package=release/"packages"/("EFHC_Bot_v"+IDENTITY.replace(".","_")+".zip")
    checksum=package.with_suffix(package.suffix+".sha256");safe(package);safe(checksum)
    if digest(package)!=C["inner_zip_sha256"] or checksum.read_bytes()!=(C["inner_zip_sha256"]+"  "+package.name+"\n").encode():
        raise ValueError("retained signed package")
    return active,env,project,baseline,volume,package,checksum
PY_FILES=r"""
import base64,json,os,stat
paths=['/app/backend/app/integrations/ads/adsgram.py','/app/backend/app/services/ads/ad_manager.py']
result=[]
for path in paths:
 st=os.lstat(path)
 if not stat.S_ISREG(st.st_mode) or st.st_size>131072:raise ValueError('source')
 raw=open(path,'rb').read();compile(raw,path,'exec')
 result.append({'uid':st.st_uid,'gid':st.st_gid,'mode':stat.S_IMODE(st.st_mode),'data':base64.b64encode(raw).decode()})
print(json.dumps(result,separators=(',',':')))
"""
def backend_files(image_or_cid,running=False):
    args=("exec",image_or_cid) if running else ("run","--rm","--network","none","--entrypoint","python",image_or_cid)
    cmd=(*args,"python","-B","-c",PY_FILES) if running else (*args,"-B","-c",PY_FILES)
    return decode_files(docker(*cmd,seconds=60,maxbytes=524288).stdout)
def verify_backend_preimage(files):
    if len(files)!=2 or any(tuple(row[:3])!=BACKEND_FILE_META or
            hashlib.sha256(row[3]).hexdigest()!=expected or git_blob(row[3])!=OLD_BLOBS[path]
            for row,path,expected in zip(files,BACKEND_PATHS,BACKEND_FILE_HASHES)):
        raise ValueError("physically verified signed backend source/mode")
def guard_preflight():
    active,env,project,baseline,volume,package,checksum=guard_predecessor()
    backend=baseline["backend"]["image"]
    files=backend_files(backend)
    if files!=backend_files(baseline["backend"]["id"],True) or files!=backend_files(baseline["scheduler"]["id"],True):
        raise ValueError("backend immutable source mismatch")
    verify_backend_preimage(files)
    return {"status":"READ_OK","source":C["source_sha"],"frontend_image":FRONTEND_IMAGE,"pwa":CURRENT_PWA,
        "backend_image":backend,"scheduler_image":baseline["scheduler"]["image"],"canonical_backend_image":image_id(BACKEND_CANONICAL),
        "backend_source_verified":True,"backend_files":[{"git_blob":git_blob(row[3]),"uid":row[0],"gid":row[1],"mode":row[2]} for row in files],
        "all_services_healthy":True}
def backend_recipe(files):
    lines=["FROM "+BACKEND_ROLLBACK]
    for filename,relative,row in zip(("adsgram.py","ad_manager.py"),BACKEND_PATHS,files):
        uid,gid,mode,_=row
        lines.append("COPY --chown="+str(uid)+":"+str(gid)+" --chmod="+format(mode,"04o")+" "+filename+" /app/"+relative)
    return ("\n".join(lines)+"\n").encode("ascii")
def verify_backend(image,old_files,new_files):
    old_layers=base_layers(BACKEND_IMAGE);new_layers=base_layers(image)
    if (image==BACKEND_IMAGE or new_layers[:len(old_layers)]!=old_layers or len(new_layers)!=len(old_layers)+2
        or image_config(image)!=image_config(BACKEND_IMAGE) or backend_files(image)!=new_files):
        raise ValueError("exact two-file backend overlay")
def patched_backend(old_files):
    verify_backend_preimage(old_files)
    return [(*old_files[0][:3],PATCHES[BACKEND_PATHS[0]].encode("utf8")),
            (*old_files[1][:3],patch_manager(old_files[1][3]))]
def guard_build():
    with sdk_lock():
        active,env,project,baseline,volume,package,checksum=guard_predecessor()
        if not BACKEND_IMAGE or GUARD_RECEIPT.exists() or any(image_optional(tag) for tag in (ROLLBACK_TAG,CANDIDATE_TAG,BACKEND_ROLLBACK,BACKEND_CANDIDATE)):
            raise ValueError("build precondition, no replay")
        proof=guard_preflight();old_files=backend_files(BACKEND_IMAGE);new_files=patched_backend(old_files)
        previous=inspect_sdk_image(FRONTEND_IMAGE);env_hash=digest(env)
        if previous["pwa"]!=CURRENT_PWA:raise ValueError("prior PWA")
        record={"status":"BUILDING","source":C["source_sha"],"public_head":PUBLIC_HEAD,"pages_sha":PAGES_SHA,
            "prior_frontend":FRONTEND_IMAGE,"prior_backend":BACKEND_IMAGE,"prior_pwa":CURRENT_PWA}
        sdk_journal(record);phase="SOURCE_VERIFY"
        try:
            with tempfile.TemporaryDirectory(prefix=".ads-guard-build-",dir=root) as name:
                stage=Path(name);extracted=stage/"signed";context=stage/"front";context.mkdir()
                bc=stage/"back";bc.mkdir()
                if bounded(["/usr/bin/python3",str(active/"scripts/release/release_package.py"),
                    "verify",str(package),str(checksum),"--extract",str(extracted)],seconds=90).stdout.decode("ascii").strip()!=C["source_sha"]:
                    raise ValueError("signed package source")
                patch_source(extracted)
                for path,row in zip(BACKEND_PATHS,new_files):
                    if (extracted/path).read_bytes()!=row[3]:raise ValueError("backend source delta")
                for filename,row in zip(("adsgram.py","ad_manager.py"),new_files):(bc/filename).write_bytes(row[3])
                (bc/"Dockerfile").write_bytes(backend_recipe(new_files))
                os.rename(extracted/"frontend",context/"frontend")
                (context/"Dockerfile").write_bytes(sdk_recipe())
                docker("tag",FRONTEND_IMAGE,ROLLBACK_TAG);docker("tag",BACKEND_IMAGE,BACKEND_ROLLBACK)
                if image_id(ROLLBACK_TAG)!=FRONTEND_IMAGE or image_id(BACKEND_ROLLBACK)!=BACKEND_IMAGE:
                    raise ValueError("rollback tag")
                phase="BACKEND_BUILD"
                docker("build","--pull=false","--network=none","--file",str(bc/"Dockerfile"),"--tag",BACKEND_CANDIDATE,str(bc),seconds=120)
                back=image_id(BACKEND_CANDIDATE);verify_backend(back,old_files,new_files)
                phase="FRONTEND_BUILD"
                docker("build","--pull=false","--file",str(context/"Dockerfile"),"--build-arg","EFHC_SOURCE_COMMIT="+C["source_sha"],
                    "--tag",CANDIDATE_TAG,str(context),seconds=660,maxbytes=8*1024*1024)
            phase="QUALIFY_FRONTEND"
            front=image_id(CANDIDATE_TAG);info=verify_derived(front,previous);verify_new_runtime(front)
            if containers(project)!=(baseline,volume) or digest(env)!=env_hash or layout()!=(active,env,project):
                raise ValueError("runtime changed")
            record.update(status="READY",candidate_backend=back,candidate_frontend=front,new_pwa=info["pwa"],
                manifest_sha256=info["manifest_sha256"],sw_sha256=info["sw_sha256"],node=info["node"],
                backend_git_blobs=[git_blob(row[3]) for row in new_files],verified_files=info["files"],
                frontend_verified=True,backend_verified=True,isolated_runtime_pass=True)
        except Exception:record.update(status="BUILD_FAILED",failure_stage=phase)
        sdk_journal(record);return record
def compose_backend(active,env,project):
    if compose_config_status(active,env,project,legacy=False)!="OK":raise ValueError("compose configuration")
    docker(*compose_args(active,env,project),"up","-d","--no-deps","--no-build","--force-recreate","backend",
        seconds=120,environment=compose_environment(env,project))
def wait_pair(active,env,project,baseline,volume,env_hash,front,back):
    end=time.monotonic()+180
    while time.monotonic()<end:
        try:
            values,actual_volume=containers(project)
            if (actual_volume!=volume or digest(env)!=env_hash or any(values[k]!=baseline[k] for k in ("db","scheduler","proxy"))
                or layout()!=(active,env,project)):raise RuntimeError("non-target runtime changed")
            if values["frontend"]["image"]==front and values["backend"]["image"]==back and live_csp()==CSP_AFTER and current_compiled(values["frontend"]["id"])==CSP_AFTER:
                return values
        except (ValueError,OSError,subprocess.SubprocessError):pass
        time.sleep(3)
    raise ValueError("frontend/backend runtime health")
def guard_apply():
    with sdk_lock():
        active,env,project,baseline,volume,package,checksum=guard_predecessor()
        safe(GUARD_RECEIPT);record=read_metadata(GUARD_RECEIPT)
        if (not BACKEND_IMAGE or record.get("status")!="READY" or record.get("source")!=C["source_sha"]
            or record.get("public_head")!=PUBLIC_HEAD or record.get("pages_sha")!=PAGES_SHA
            or record.get("prior_backend")!=BACKEND_IMAGE or record.get("prior_frontend")!=FRONTEND_IMAGE
            or record.get("backend_verified") is not True or record.get("frontend_verified") is not True
            or record.get("isolated_runtime_pass") is not True or image_id(BACKEND_ROLLBACK)!=BACKEND_IMAGE
            or image_id(ROLLBACK_TAG)!=FRONTEND_IMAGE or image_id(BACKEND_CANDIDATE)!=record.get("candidate_backend")
            or image_id(CANDIDATE_TAG)!=record.get("candidate_frontend")):raise ValueError("qualified candidate")
        old_files=backend_files(BACKEND_IMAGE);new_files=patched_backend(old_files)
        if record.get("backend_git_blobs")!=[git_blob(row[3]) for row in new_files]:
            raise ValueError("qualified backend source changed")
        back=image_id(BACKEND_CANDIDATE);front=image_id(CANDIDATE_TAG)
        verify_backend(back,old_files,new_files);info=verify_derived(front,inspect_sdk_image(FRONTEND_IMAGE))
        if info["pwa"]!=record.get("new_pwa") or info["manifest_sha256"]!=record.get("manifest_sha256") or info["sw_sha256"]!=record.get("sw_sha256"):
            raise ValueError("qualified PWA changed")
        env_hash=digest(env);record.update(status="ACTIVATING");sdk_journal(record)
        phase="BACKEND_ACTIVATION";frontend_attempted=False
        try:
            docker("tag",back,BACKEND_CANONICAL)
            if image_id(BACKEND_CANONICAL)!=back:raise ValueError("backend canonical tag")
            compose_backend(active,env,project)
            wait_pair(active,env,project,baseline,volume,env_hash,FRONTEND_IMAGE,back)
            phase="FRONTEND_ACTIVATION";frontend_attempted=True
            docker("tag",front,CANONICAL_TAG)
            if image_id(CANONICAL_TAG)!=front:raise ValueError("frontend canonical tag")
            compose_frontend(active,env,project)
            phase="POST_VERIFY"
            values=wait_pair(active,env,project,baseline,volume,env_hash,front,back)
            if backend_files(values["backend"]["id"],True)!=new_files:raise ValueError("active backend source")
            if json.loads(docker("exec",values["frontend"]["id"],"node","-e",NODE_VERIFY,C["source_sha"],seconds=120,maxbytes=4096).stdout)!=info:
                raise ValueError("active frontend inventory")
            raw=bounded(["/usr/bin/curl","--silent","--show-error","--fail","--max-time","8","--noproxy","*",
                "--resolve",DOMAIN+":443:127.0.0.1","https://"+DOMAIN+"/pwa-build.json"],seconds=12,maxbytes=2*1024*1024).stdout
            if hashlib.sha256(raw).hexdigest()!=info["manifest_sha256"]:raise ValueError("active PWA manifest")
            record.update(status="SUCCESS",db_volume_preserved=True,environment_preserved=True,scheduler_preserved=True,
                non_target_runtime_preserved=True,signed_source_preserved=True,frontend_id=values["frontend"]["id"],backend_id=values["backend"]["id"])
        except Exception:
            record["failure_stage"]=phase
            try:
                docker("tag",BACKEND_IMAGE,BACKEND_CANONICAL);docker("tag",FRONTEND_IMAGE,CANONICAL_TAG)
                if image_id(BACKEND_CANONICAL)!=BACKEND_IMAGE or image_id(CANONICAL_TAG)!=FRONTEND_IMAGE:raise ValueError("rollback tags")
                compose_backend(active,env,project)
                if frontend_attempted:compose_frontend(active,env,project)
                wait_pair(active,env,project,baseline,volume,env_hash,FRONTEND_IMAGE,BACKEND_IMAGE)
                record.update(status="ROLLED_BACK")
            except Exception:record.update(status="RECONCILE_REQUIRED")
        sdk_journal(record);return record
def guard_status():
    if not GUARD_RECEIPT.exists():return {"status":"NOT_STARTED"}
    safe(GUARD_RECEIPT);return read_metadata(GUARD_RECEIPT)
'''

def start(control,raw,approval=None,test_proof=None,mode="preflight"):
    try:
        c,_=series.configured_candidate(raw)
        if mode not in {"preflight","build","apply","status"}:raise ValueError("mode")
        if mode in {"build","apply"}:authorize(test_proof,approval)
        pins={"C":c,"IDENTITY":series.TARGET_IDENTITY,"PUBLIC_SHA":csp.PUBLIC_SHA,
            "SOURCE_BLOBS":csp.SOURCE_BLOBS,"BEFORE_SHA":csp.BEFORE_SHA,"AFTER_SHA":csp.AFTER_SHA,
            "EXPECTED_WORKER":series.EXPECTED_WORKER,"APPROVED_OLD_IMAGE":csp.APPROVED_OLD_IMAGE,
            "CSP_BEFORE":csp.CSP_BEFORE,"CSP_AFTER":csp.CSP_AFTER,"PUBLIC_HEAD":PUBLIC_HEAD,"PAGES_SHA":PAGES_SHA,
            "PATCHES":PATCHES,"OLD_BLOBS":OLD_BLOBS,"NEW_BLOBS":NEW_BLOBS,"LOCK_BLOB":sdk.LOCK_BLOB,
            "PACKAGE_BLOB":sdk.PACKAGE_BLOB,"PRIOR_IMAGE":FRONTEND_IMAGE,"PREVIOUS_HEAD":sdk.PUBLIC_HEAD,
            "FRONTEND_IMAGE":FRONTEND_IMAGE,"CURRENT_PWA":CURRENT_PWA,"BACKEND_IMAGE":BACKEND_IMAGE,
            "BACKEND_FILE_META":BACKEND_FILE_META,"BACKEND_FILE_HASHES":BACKEND_FILE_HASHES}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        def watch():
            try:
                script=prefix+recovery.recovery_paths(prior.COMMON)+csp.REMOTE+sdk.REMOTE+REMOTE+"\nprint(json.dumps(guard_"+mode+"(),separators=(\",\",\":\")))\n"
                command=recovery.fixed_command(script)
                if len(command.encode("utf8"))>120000:raise ValueError("command bound")
                value=json.loads(prior.transport_for(control).call(command,b"",1100 if mode=="build" else 500 if mode=="apply" else 120))
                recovery.publish("BRIDGE_ADSGRAM_GUARD",value)
            except Exception:print("BRIDGE_ADSGRAM_GUARD_UNKNOWN_NO_RETRY",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:print("BRIDGE_ADSGRAM_GUARD_BLOCKED_NO_MUTATION",flush=True)
