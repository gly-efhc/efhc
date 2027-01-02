"""Prepare/activate exact AdsGram SDK frontend build without changing signed release."""
import json
import threading

from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_series_0007 as series
from . import release_adsgram_csp_0007 as csp

PUBLIC_HEAD="c74e736a60bd7552143514fbe2e80d53d5e76428"
# Exact qualified merged TEST source; build/apply still require actual publication proof.
PAGES_SHA="0286205910cbea6b277ed4a9f52be339fe67d583"
PATCHES={"frontend/src/lib/ads/loadScript.ts":"const scriptPromises = new Map<string, Promise<void>>();\n\ntype ScriptFailureStage = \"script_error\" | \"timeout\" | \"missing_global\" | \"csp\";\ntype ScriptLoadOptions = { timeoutMs?: number; isReady?: () => boolean };\n\nclass ProviderScriptLoadError extends Error {\n  readonly sdkStage: ScriptFailureStage;\n\n  constructor(stage: ScriptFailureStage) {\n    super(\"SDK_LOAD_FAILED\");\n    this.name = \"ProviderScriptLoadError\";\n    this.sdkStage = stage;\n  }\n}\n\nexport function loadProviderScript(\n  src: string,\n  attributes: Record<string, string> = {},\n  options: ScriptLoadOptions = {},\n): Promise<void> {\n  const normalized = String(src || \"\").trim();\n  if (!normalized || typeof document === \"undefined\") {\n    return Promise.reject(new ProviderScriptLoadError(\"script_error\"));\n  }\n  const attrKey = Object.entries(attributes)\n    .sort(([a], [b]) => a.localeCompare(b))\n    .map(([key, value]) => `${key}=${value}`)\n    .join(\"&\");\n  const cacheKey = `${normalized}|${attrKey}`;\n  const cached = scriptPromises.get(cacheKey);\n  if (cached) return cached;\n\n  const existing = Array.from(document.querySelectorAll<HTMLScriptElement>(\n    \"script[data-efhc-provider-src]\",\n  )).find(item => item.dataset.efhcProviderSrc === cacheKey);\n  if (existing?.dataset.efhcLoaded === \"1\" && (!options.isReady || options.isReady())) {\n    return Promise.resolve();\n  }\n  // An untracked or failed element cannot complete a new promise. Remove only\n  // our exact matching provider element, never an unrelated script.\n  existing?.remove();\n  if (options.isReady?.()) return Promise.resolve();\n\n  const script = document.createElement(\"script\");\n  script.async = true;\n  script.src = normalized;\n  script.dataset.efhcProviderSrc = cacheKey;\n  for (const [name, value] of Object.entries(attributes)) {\n    script.setAttribute(name, value);\n  }\n\n  let resolveLoad: () => void = () => {};\n  let rejectLoad: (error: Error) => void = () => {};\n  const promise = new Promise<void>((resolve, reject) => {\n    resolveLoad = resolve;\n    rejectLoad = reject;\n  });\n  scriptPromises.set(cacheKey, promise);\n\n  let settled = false;\n  let timer: number | undefined;\n  let cspBlocked = false;\n  const onPolicyViolation = (event: SecurityPolicyViolationEvent) => {\n    if (![\"script-src\", \"script-src-elem\"].includes(event.effectiveDirective)) return;\n    // Only the exact SDK URL, or its exact origin when browser redacts the\n    // cross-origin blocked URI, may contribute this categorical diagnostic.\n    if (event.blockedURI === normalized || event.blockedURI === new URL(normalized, document.baseURI).origin) {\n      cspBlocked = true;\n    }\n  };\n  const cleanup = () => {\n    if (timer !== undefined) window.clearTimeout(timer);\n    script.removeEventListener(\"load\", onLoad);\n    script.removeEventListener(\"error\", onError);\n    document.removeEventListener(\"securitypolicyviolation\", onPolicyViolation);\n  };\n  const fail = (stage: ScriptFailureStage) => {\n    if (settled) return;\n    settled = true;\n    cleanup();\n    if (scriptPromises.get(cacheKey) === promise) scriptPromises.delete(cacheKey);\n    script.remove();\n    rejectLoad(new ProviderScriptLoadError(stage));\n  };\n  const onLoad = () => {\n    if (settled) return;\n    if (options.isReady && !options.isReady()) {\n      fail(\"missing_global\");\n      return;\n    }\n    settled = true;\n    cleanup();\n    script.dataset.efhcLoaded = \"1\";\n    // The loaded DOM element and SDK are authoritative, not an immortal promise.\n    if (scriptPromises.get(cacheKey) === promise) scriptPromises.delete(cacheKey);\n    resolveLoad();\n  };\n  const onError = () => fail(cspBlocked ? \"csp\" : \"script_error\");\n  script.addEventListener(\"load\", onLoad);\n  script.addEventListener(\"error\", onError);\n  document.addEventListener(\"securitypolicyviolation\", onPolicyViolation);\n  // Every provider has a finite loader lease. AdsGram supplies its existing\n  // stricter 8s deadline; other adapters retain their outer playback deadline.\n  timer = window.setTimeout(() => fail(cspBlocked ? \"csp\" : \"timeout\"), options.timeoutMs ?? 15_000);\n  try {\n    document.head.appendChild(script);\n  } catch {\n    fail(\"script_error\");\n  }\n  return promise;\n}\n","frontend/src/lib/ads/providers/adsgram.ts":"import { loadProviderScript } from \"../loadScript\";\nimport type { AdProviderClientAdapter, ProviderShowResult } from \"../types\";\n\ntype AdsGramResult = { done: boolean; error: boolean; state?: string; description?: string };\ntype AdsGramEvent = \"onTooLongSession\" | \"onNonStopShow\" | \"onBannerNotFound\";\n\ndeclare global {\n  interface Window {\n    Adsgram?: {\n      init(args: { blockId: string; debug?: boolean }): {\n        show(): Promise<AdsGramResult>;\n        destroy(): void;\n        addEventListener(event: AdsGramEvent, callback: () => void): void;\n        removeEventListener(event: AdsGramEvent, callback: () => void): void;\n      };\n    };\n  }\n}\n\nconst ADSGRAM_SDK = \"https://sad.adsgram.ai/js/sad.min.js\";\n\nasync function adsgramDeadline<T>(\n  promise: Promise<T>, ms: number, code: string, onTimeout?: () => void,\n): Promise<T> {\n  let timer: number | undefined;\n  try {\n    return await Promise.race([\n      promise,\n      new Promise<T>((_resolve, reject) => {\n        timer = window.setTimeout(() => {\n          reject(new Error(code));\n          try { onTimeout?.(); } catch { /* SDK cleanup cannot alter the result. */ }\n        }, ms);\n      }),\n    ]);\n  } finally {\n    if (timer !== undefined) window.clearTimeout(timer);\n  }\n}\n\nexport const adsgramClientAdapter: AdProviderClientAdapter = {\n  code: \"adsgram\",\n  async show(publicConfig): Promise<ProviderShowResult> {\n    const blockId = String(publicConfig.block_id || \"\").trim();\n    if (!blockId) throw new Error(\"NOT_CONFIGURED\");\n    await loadProviderScript(ADSGRAM_SDK, {}, {\n      timeoutMs: 8_000,\n      isReady: () => typeof window.Adsgram?.init === \"function\",\n    });\n    if (!window.Adsgram?.init) throw new Error(\"SDK_LOAD_FAILED\");\n    const controller = window.Adsgram.init({\n      blockId,\n      debug: Boolean(publicConfig.debug),\n    });\n    // These official events replace the SDK's default Telegram alert.\n    let rejectSdkEvent: (error: Error) => void = () => {};\n    const sdkEvent = new Promise<never>((_resolve, reject) => { rejectSdkEvent = reject; });\n    const events: [AdsGramEvent, () => void][] = [\n      [\"onTooLongSession\", () => rejectSdkEvent(new Error(\"PROVIDER_SESSION_EXPIRED\"))],\n      [\"onNonStopShow\", () => rejectSdkEvent(new Error(\"PROVIDER_COOLDOWN\"))],\n      [\"onBannerNotFound\", () => rejectSdkEvent(new Error(\"NO_FILL\"))],\n    ];\n    let result: AdsGramResult;\n    try {\n      for (const [event, handler] of events) controller.addEventListener(event, handler);\n      result = await adsgramDeadline(\n        Promise.race([controller.show(), sdkEvent]), 180_000, \"PLAYBACK_TIMEOUT\", () => controller.destroy(),\n      );\n    } catch (error: unknown) {\n      if (error instanceof Error && [\"PLAYBACK_TIMEOUT\", \"PROVIDER_SESSION_EXPIRED\", \"PROVIDER_COOLDOWN\", \"NO_FILL\"].includes(error.message)) throw error;\n      const failure = error as Partial<AdsGramResult> | null;\n      if (failure?.done === false && failure.error === false) throw new Error(\"USER_SKIPPED\");\n      if (failure?.state === \"load\") throw new Error(\"PROVIDER_ERROR\");\n      throw new Error(\"PLAYBACK_FAILED\");\n    } finally {\n      for (const [event, handler] of events) controller.removeEventListener(event, handler);\n    }\n    if (result?.done !== true || result.error !== false) {\n      throw new Error(result?.error === false ? \"USER_SKIPPED\" : \"PLAYBACK_FAILED\");\n    }\n    return {\n      completed: true,\n      shown: true,\n      payload: { done: true, shown: true, error: false },\n    };\n  },\n};\n","frontend/src/lib/ads/AdManager.ts":"import { ApiError, apiRequest } from \"../api\";\nimport { cmp8 } from \"../format\";\nimport { getClientAdProvider } from \"./providers\";\nimport type {\n  AdRunPhase,\n  AdRunResult,\n  AdSessionState,\n  NormalizedAdError,\n  ProviderShowResult,\n} from \"./types\";\n\nconst KNOWN_ERRORS = new Set<NormalizedAdError>([\n  \"NO_FILL\",\n  \"NOT_CONFIGURED\",\n  \"DISABLED\",\n  \"NOT_SUPPORTED\",\n  \"GEO_NOT_SUPPORTED\",\n  \"LANG_NOT_SUPPORTED\",\n  \"SDK_LOAD_FAILED\",\n  \"TIMEOUT\",\n  \"PLAYBACK_TIMEOUT\",\n  \"PLAYBACK_FAILED\",\n  \"USER_SKIPPED\",\n  \"PROVIDER_ERROR\",\n  \"VERIFICATION_FAILED\",\n  \"DAILY_LIMIT_REACHED\",\n  \"SESSION_EXPIRED\",\n  \"PROVIDER_SESSION_EXPIRED\",\n  \"PROVIDER_COOLDOWN\",\n  \"REWARD_NOT_ALLOWED\",\n]);\n\nexport class AdManagerClientError extends Error {\n  code: NormalizedAdError;\n  session?: AdSessionState;\n\n  constructor(code: NormalizedAdError, session?: AdSessionState) {\n    super(code);\n    this.name = \"AdManagerClientError\";\n    this.code = code;\n    this.session = session;\n  }\n}\n\nfunction normalizedError(error: unknown): NormalizedAdError {\n  if (error instanceof AdManagerClientError) return error.code;\n  let raw = \"\";\n  if (error instanceof ApiError) {\n    const payload = error.payload as { detail?: unknown } | undefined;\n    raw = String(error.code || payload?.detail || \"\");\n  } else if (error instanceof Error) {\n    raw = error.message;\n  }\n  const code = raw.trim().toUpperCase() as NormalizedAdError;\n  return KNOWN_ERRORS.has(code) ? code : \"PROVIDER_ERROR\";\n}\n\nfunction headers(appLanguage: string): Record<string, string> {\n  return {\n    \"X-App-Language\": String(appLanguage || \"en\"),\n    \"X-EFHC-Platform\": \"telegram-miniapp\",\n  };\n}\n\nasync function createSession(\n  taskCode: string,\n  appLanguage: string,\n): Promise<AdSessionState> {\n  return await apiRequest<AdSessionState>(\"/ads/session\", \"POST\", {\n    headers: headers(appLanguage),\n    body: { task_code: taskCode },\n  });\n}\n\nasync function clientTelemetry(\n  session: AdSessionState,\n  eventType: \"ad_requested\" | \"preload_started\" | \"preload_success\" | \"preload_failed\" | \"client_failure\",\n  metadata: Record<string, unknown> = {},\n): Promise<void> {\n  try {\n    await apiRequest(\n      `/ads/session/${encodeURIComponent(session.session_id)}/event`,\n      \"POST\",\n      { body: { event_type: eventType, metadata } },\n    );\n  } catch {\n    // Telemetry не имеет права ломать показ или reward flow.\n  }\n}\n\nasync function markShown(session: AdSessionState): Promise<AdSessionState> {\n  return await apiRequest<AdSessionState>(\n    `/ads/session/${encodeURIComponent(session.session_id)}/shown`,\n    \"POST\",\n  );\n}\n\nasync function clientComplete(\n  session: AdSessionState,\n  result: ProviderShowResult,\n): Promise<AdSessionState> {\n  return await apiRequest<AdSessionState>(\n    `/ads/session/${encodeURIComponent(session.session_id)}/client-complete`,\n    \"POST\",\n    {\n      body: {\n        payload: {\n          shown: result.shown !== false,\n          completed: result.completed,\n          ...(result.payload || {}),\n        },\n      },\n    },\n  );\n}\n\nasync function getSession(session: AdSessionState): Promise<AdSessionState> {\n  return await apiRequest<AdSessionState>(\n    `/ads/session/${encodeURIComponent(session.session_id)}`,\n    \"GET\",\n  );\n}\n\nasync function waitForServerVerification(\n  initial: AdSessionState,\n  onPhase?: (phase: AdRunPhase) => void,\n): Promise<AdSessionState> {\n  let current = initial;\n  const deadline = Date.now() + 30_000;\n  onPhase?.(\"verifying\");\n  while (Date.now() < deadline) {\n    if (current.rewarded || [\"failed\", \"fraud_rejected\", \"expired\", \"no_fill\"].includes(current.status)) {\n      return current;\n    }\n    await new Promise((resolve) => window.setTimeout(resolve, 1500));\n    current = await getSession(current);\n  }\n  return current;\n}\n\nfunction noFill(session: AdSessionState): boolean {\n  return session.status === \"no_fill\" || session.failure_code === \"NO_FILL\";\n}\n\nasync function withProviderTimeout<T>(promise: Promise<T>, seconds: unknown): Promise<T> {\n  const timeoutMs = Math.max(1_000, Number(seconds || 8) * 1_000);\n  let timer: number | undefined;\n  try {\n    return await Promise.race([\n      promise,\n      new Promise<T>((_resolve, reject) => {\n        timer = window.setTimeout(() => reject(new Error(\"TIMEOUT\")), timeoutMs);\n      }),\n    ]);\n  } finally {\n    if (timer !== undefined) window.clearTimeout(timer);\n  }\n}\n\nexport class AdManager {\n  static async runRewardedAd(args: {\n    taskCode: string;\n    appLanguage: string;\n    onPhase?: (phase: AdRunPhase) => void;\n    requireZeroReward?: boolean;\n  }): Promise<AdRunResult> {\n    args.onPhase?.(\"loading\");\n    let session: AdSessionState;\n    try {\n      session = await createSession(args.taskCode, args.appLanguage);\n    } catch (error) {\n      const code = normalizedError(error);\n      args.onPhase?.(code === \"DAILY_LIMIT_REACHED\" ? \"daily_limit\" : \"failed\");\n      throw new AdManagerClientError(code);\n    }\n\n    if (args.requireZeroReward && cmp8(session.reward_efhcb, \"0.00000000\") !== 0) {\n      args.onPhase?.(\"failed\");\n      throw new AdManagerClientError(\"REWARD_NOT_ALLOWED\", session);\n    }\n\n    if (noFill(session) || !session.provider?.code) {\n      args.onPhase?.(\"no_fill\");\n      throw new AdManagerClientError(\"NO_FILL\", session);\n    }\n    const adapter = getClientAdProvider(session.provider.code);\n    const publicConfig = session.provider.public_config || {};\n    let result: ProviderShowResult;\n    if (publicConfig.preload === true) await clientTelemetry(session, \"preload_started\");\n    try {\n      args.onPhase?.(\"viewing\");\n      result = adapter.code === \"adsgram\"\n        ? await adapter.show(publicConfig)\n        : await withProviderTimeout(adapter.show(publicConfig), publicConfig.efhc_timeout_sec);\n      if (publicConfig.preload === true) await clientTelemetry(session, \"preload_success\");\n    } catch (error) {\n      const code = normalizedError(error);\n      // One assigned provider per task. Client failures are diagnostic only.\n      const sdkStage = error instanceof Error && \"sdkStage\" in error\n        && typeof error.sdkStage === \"string\"\n        && [\"script_error\", \"timeout\", \"missing_global\", \"csp\"].includes(error.sdkStage)\n        ? error.sdkStage : undefined;\n      void clientTelemetry(session, \"client_failure\", {\n        reason: code, ...(code === \"SDK_LOAD_FAILED\" && sdkStage ? { sdk_stage: sdkStage } : {}),\n      });\n      args.onPhase?.(code === \"NO_FILL\" ? \"no_fill\" : \"failed\");\n      throw new AdManagerClientError(code, session);\n    }\n    if (result.noFill || result.skipped || !result.completed) {\n      const code = result.noFill ? \"NO_FILL\" : \"USER_SKIPPED\";\n      void clientTelemetry(session, \"client_failure\", { reason: code });\n      throw new AdManagerClientError(code, session);\n    }\n\n    if (result.shown !== false) {\n      session = await markShown(session);\n    }\n    args.onPhase?.(\"verifying\");\n    try {\n      session = await clientComplete(session, result);\n    } catch (error) {\n      const code = normalizedError(error);\n      throw new AdManagerClientError(code, session);\n    }\n\n    if (!session.rewarded && session.verification_level === \"B\") {\n      session = await waitForServerVerification(session, args.onPhase);\n    }\n    if (session.rewarded) {\n      args.onPhase?.(\"rewarded\");\n    } else if (session.status === \"no_fill\") {\n      args.onPhase?.(\"no_fill\");\n    } else if ([\"failed\", \"fraud_rejected\", \"expired\"].includes(session.status)) {\n      args.onPhase?.(\"failed\");\n    }\n    return { session, rewardEfhcb: session.reward_efhcb };\n  }\n}\n\nexport function adManagerErrorCode(error: unknown): NormalizedAdError {\n  return normalizedError(error);\n}\n"}
OLD_BLOBS={
    "frontend/src/lib/ads/loadScript.ts":"d96d34dc0655c01d5f0058e522cbd45d19e4e7c1",
    "frontend/src/lib/ads/providers/adsgram.ts":"3948ad79f4e1f96328172cc986d5be4e0ca743a4",
    "frontend/src/lib/ads/AdManager.ts":"708b642c94db456b46c857b13255bac8a479616b",
}
NEW_BLOBS={
    "frontend/src/lib/ads/loadScript.ts":"044ad0d6a89ba1448baea32e7aeb40ce1cdb4860",
    "frontend/src/lib/ads/providers/adsgram.ts":"b8965334a8fb670bfb36744bdd439c4ffe70a3de",
    "frontend/src/lib/ads/AdManager.ts":"31517b8e9ff09623f167ca92895c1d9fefaa8f25",
}
LOCK_BLOB="bcab8f356ec09a8c9b133b29ebb2063891951306"
PACKAGE_BLOB="27b79303046684983d47eee2342376a1ff7c927f"
PRIOR_IMAGE="sha256:1711e1e4f7930fd2cca202c9ef56168052213e3171b1db54493bc3e20283b690"
def authorized(raw,approval):
    if not PAGES_SHA or approval!=csp.APPROVAL:
        raise ValueError("exact published TEST/OWNER approval required")
    if json.loads(raw)!={"public_head":PUBLIC_HEAD,"pages_build_sha":PAGES_SHA,
                        "native_pass":True,"test_publication_verified":True}:
        raise ValueError("exact TEST proof")

REMOTE=r'''
import contextlib
SDK_RECEIPT=root/("adsgram-sdk-"+C["series"]+"-"+PUBLIC_HEAD[:12]+".json")
ROLLBACK_TAG="efhc-frontend:adsgram-sdk-pre-"+PUBLIC_HEAD[:12]
CANDIDATE_TAG="efhc-frontend:adsgram-sdk-"+PUBLIC_HEAD[:12]
CANONICAL_TAG="efhc-frontend:"+C["source_sha"]
def sdk_journal(value):
    if SDK_RECEIPT.exists():
        safe(SDK_RECEIPT)
        with tempfile.TemporaryDirectory(prefix=".ads-sdk-journal-",dir=root) as name:
            path=Path(name)/"next";put(path,pure(value));os.replace(path,SDK_RECEIPT)
    else:put(SDK_RECEIPT,pure(value))
    sync_dir(root)

@contextlib.contextmanager
def sdk_lock():
    safe(release/"update.lock");safe(state/"state.json");safe(state/"state.lock");safe(worker)
    with os.fdopen(os.open(release/"update.lock",os.O_RDONLY|os.O_NOFOLLOW),"rb") as guard, \
         os.fdopen(os.open(state/"state.lock",os.O_RDONLY|os.O_NOFOLLOW),"rb") as journal_guard:
        fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        fcntl.flock(journal_guard,fcntl.LOCK_SH|fcntl.LOCK_NB)
        if (digest(worker)!=EXPECTED_WORKER or json.loads((state/"state.json").read_bytes()).get("active") is not None):
            raise ValueError("release worker busy or changed")
        yield

def sdk_predecessor():
    active,env,project=layout()
    safe(RECEIPT_PATH);receipt=read_metadata(RECEIPT_PATH)
    baseline,volume=containers(project)
    if (receipt.get("status")!="SUCCESS" or receipt.get("new_image")!=PRIOR_IMAGE
            or receipt.get("source")!=C["source_sha"] or baseline["frontend"]["image"]!=PRIOR_IMAGE
            or image_id(CANONICAL_TAG)!=PRIOR_IMAGE or live_csp()!=CSP_AFTER
            or current_compiled(baseline["frontend"]["id"])!=CSP_AFTER
            or compose_config_status(active,env,project,legacy=False)!="OK"):
        raise ValueError("exact prior overlay")
    package=release/"packages"/("EFHC_Bot_v"+IDENTITY.replace(".","_")+".zip")
    checksum=package.with_suffix(package.suffix+".sha256");safe(package);safe(checksum)
    if (digest(package)!=C["inner_zip_sha256"] or
        checksum.read_bytes()!=(C["inner_zip_sha256"]+"  "+package.name+"\n").encode()):
        raise ValueError("signed package")
    return active,env,project,baseline,volume,package,checksum

def sdk_recipe():
    # Same exact verified runtime image in both stages. Production dependencies
    # are preserved; network permitted only for lockfile-based npm install.
    return ("FROM "+ROLLBACK_TAG+" AS build\n"
            "USER root\nWORKDIR /app/frontend\n"
            "RUN rm -rf /app/frontend/.next /app/frontend/public /app/frontend/node_modules\n"
            "COPY frontend/package.json frontend/package-lock.json ./\n"
            "RUN env -u NODE_ENV npm ci --include=dev --ignore-scripts --no-audit --no-fund\n"
            "COPY frontend/ ./\n"
            "ARG EFHC_SOURCE_COMMIT\n"
            "RUN --network=none printf '%s\\n' \"$EFHC_SOURCE_COMMIT\" > .efhc-build-id && env -u NODE_ENV npm run build && env -u NODE_ENV node pwa/build-release-pwa.mjs && rm -rf .next/cache\n"
            "FROM "+ROLLBACK_TAG+"\nUSER root\n"
            "RUN rm -rf /app/frontend/.next /app/frontend/public\n"
            "COPY --from=build --chown=node:node /app/frontend/.next/ /app/frontend/.next/\n"
            "COPY --from=build --chown=node:node /app/frontend/public/ /app/frontend/public/\n"
            "COPY --from=build --chown=node:node /app/frontend/next.config.js /app/frontend/next.config.js\n"
            "USER node\n").encode("ascii")

NODE_VERIFY=r"""
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const root='/app/frontend',source=process.argv[1];
const read=p=>fs.readFileSync(path.join(root,p));
const hash=b=>crypto.createHash('sha256').update(b).digest('hex');
const req=(b)=>{if(!b)process.exit(1)};
req(process.versions.node.split('.')[0]==='24');
req(read('.efhc-build-id').toString().trim()===source&&read('.next/BUILD_ID').toString().trim()===source);
const m=JSON.parse(read('public/pwa-build.json'));
req(m.source_commit===source&&m.next_build_id===source&&m.static_export===false&&/^[a-f0-9]{24}$/.test(m.build_id));
req(m.generated_from==='actual_next_server_static_build'&&m.public_routes.length===62);
const routes=new Set(m.public_routes),keys=Object.keys(m.asset_sha256);
req(keys.length===m.precache.length&&keys.length<=3000&&new Set(m.precache).size===keys.length);
for(const u of m.precache){
 req(u.startsWith('/')&&!u.includes('..')&&!/[?#\\]/.test(u));
 let f=u.startsWith('/_next/static/')?'.next'+u.slice(6):
  routes.has(u)&&u!='/offline.html'&&u!='/offline-readonly.html'?'.next/server/pages/'+(u==='/'?'index':u.slice(1))+'.html':'public'+u;
 const b=read(f);req(hash(b)===m.asset_sha256[u]);
 if(routes.has(u))req(b.toString().includes('name="efhc-build-id" content="'+m.build_id+'"'));
}
const sw=read('public/sw.js');req(sw.toString().includes(m.build_id));
const config=read('next.config.js');
process.stdout.write(JSON.stringify({node:process.versions.node,pwa:m.build_id,files:keys.length,routes:m.public_routes.length,
    sw_sha256:hash(sw),manifest_sha256:hash(read('public/pwa-build.json')),config_sha256:hash(config)}));
"""
def inspect_sdk_image(image):
    raw=docker("run","--rm","--network","none","--entrypoint","node",image,
        "-e",NODE_VERIFY,C["source_sha"],seconds=120,maxbytes=4096).stdout
    value=json.loads(raw)
    if (set(value)!={"node","pwa","files","routes","sw_sha256","manifest_sha256","config_sha256"}
            or not re.fullmatch(r"24\.[0-9]+\.[0-9]+",value["node"]) or not re.fullmatch(r"[a-f0-9]{24}",value["pwa"])
            or value["routes"]!=62 or not 0<value["files"]<=3000 or value["config_sha256"]!=AFTER_SHA
            or any(not re.fullmatch(r"[a-f0-9]{64}",value[key]) for key in ("sw_sha256","manifest_sha256"))):
        raise ValueError("fresh image manifest inventory")
    return value

NODE_RUNNING=r"""
const {spawn}=require('node:child_process'),fs=require('node:fs');
const m=JSON.parse(fs.readFileSync('/app/frontend/public/pwa-build.json','utf8'));
const child=spawn('npm',['run','start'],{cwd:'/app/frontend',stdio:'ignore'});
const deadline=Date.now()+45000;
(async()=>{try{
 while(Date.now()<deadline){
  try{
   const r=await fetch('http://127.0.0.1:3000/',{method:'GET',signal:AbortSignal.timeout(3000)});
   const b=await r.text();
   const p=await fetch('http://127.0.0.1:3000/pwa-build.json',{signal:AbortSignal.timeout(3000)});
   const q=await p.json();
   if(r.ok&&p.ok&&r.headers.get('content-security-policy')===process.argv[1]&&q.build_id===m.build_id&&b.includes(m.build_id)){
    process.stdout.write('PASS');return;
   }
  }catch{}
  await new Promise(r=>setTimeout(r,500));
 }
 process.exitCode=1;
}finally{child.kill('SIGTERM')}})();
"""
def verify_new_runtime(image):
    if docker("run","--rm","--network","none","--entrypoint","node",image,
        "-e",NODE_RUNNING,CSP_AFTER,seconds=65,maxbytes=128).stdout!=b"PASS":
        raise ValueError("isolated runtime")

def verify_derived(image,previous):
    before=base_layers(PRIOR_IMAGE);after=base_layers(image)
    if (image==PRIOR_IMAGE or after[:len(before)]!=before or len(after)!=len(before)+4
            or image_config(image)!=image_config(PRIOR_IMAGE) or candidate_compiled(image)!=CSP_AFTER):
        raise ValueError("fresh image layer/config")
    info=inspect_sdk_image(image)
    if info["node"]!=previous["node"] or info["pwa"]==previous["pwa"] or info["sw_sha256"]==previous["sw_sha256"]:
        raise ValueError("new generation or Node identity")
    return info

def sdk_build():
    with sdk_lock():
        active,env,project,baseline,volume,package,checksum=sdk_predecessor()
        if SDK_RECEIPT.exists() or image_optional(CANDIDATE_TAG) or image_optional(ROLLBACK_TAG):
            raise ValueError("existing candidate; no replay")
        previous=inspect_sdk_image(PRIOR_IMAGE)
        env_hash=digest(env)
        phase="SOURCE_VERIFY"
        record={"status":"BUILDING","source":C["source_sha"],"public_head":PUBLIC_HEAD,"pages_sha":PAGES_SHA,
            "prior_image":PRIOR_IMAGE,"prior_pwa":previous["pwa"],"node":previous["node"]}
        sdk_journal(record)
        try:
            with tempfile.TemporaryDirectory(prefix=".ads-sdk-build-",dir=root) as name:
                stage=Path(name);extracted=stage/"signed";context=stage/"context";context.mkdir()
                if bounded(["/usr/bin/python3",str(active/"scripts/release/release_package.py"),
                    "verify",str(package),str(checksum),"--extract",str(extracted)],seconds=90).stdout.decode("ascii").strip()!=C["source_sha"]:
                    raise ValueError("verified package source")
                if set(PATCHES)!=set(OLD_BLOBS) or set(PATCHES)!=set(NEW_BLOBS):raise ValueError("patch inventory")
                for relative,content in PATCHES.items():
                    path=extracted/relative
                    if blob(path)!=OLD_BLOBS[relative]:raise ValueError("signed patch input")
                    path.write_bytes(content.encode("utf8"))
                    if blob(path)!=NEW_BLOBS[relative]:raise ValueError("qualified patch blob")
                config=extracted/"frontend/next.config.js"
                config.write_bytes(patch_config(config.read_bytes()))
                if (blob(extracted/"frontend/package-lock.json")!=LOCK_BLOB
                        or blob(extracted/"frontend/package.json")!=PACKAGE_BLOB):
                    raise ValueError("unchanged package lock")
                os.rename(extracted/"frontend",context/"frontend")
                (context/"Dockerfile").write_bytes(sdk_recipe())
                phase="BUILD"
                docker("tag",PRIOR_IMAGE,ROLLBACK_TAG)
                if image_id(ROLLBACK_TAG)!=PRIOR_IMAGE:raise ValueError("rollback tag")
                docker("build","--pull=false","--file",str(context/"Dockerfile"),
                    "--build-arg","EFHC_SOURCE_COMMIT="+C["source_sha"],"--tag",CANDIDATE_TAG,
                    str(context),seconds=660,maxbytes=8*1024*1024)
            phase="QUALIFY_IMAGE"
            built=image_id(CANDIDATE_TAG)
            info=verify_derived(built,previous);verify_new_runtime(built)
            if containers(project)!=(baseline,volume) or digest(env)!=env_hash or layout()!=(active,env,project):
                raise ValueError("runtime changed")
            record.update(status="READY",candidate_image=built,new_pwa=info["pwa"],new_sw_sha256=info["sw_sha256"],
                new_manifest_sha256=info["manifest_sha256"],verified_files=info["files"],verified_routes=info["routes"],
                image_verified=True,isolated_runtime_pass=True)
        except Exception:
            record.update(status="BUILD_FAILED",failure_stage=phase)
        sdk_journal(record);return record

def sdk_apply():
    with sdk_lock():
        active,env,project,baseline,volume,package,checksum=sdk_predecessor()
        safe(SDK_RECEIPT);record=read_metadata(SDK_RECEIPT)
        if (record.get("status")!="READY" or record.get("source")!=C["source_sha"] or record.get("public_head")!=PUBLIC_HEAD
                or record.get("pages_sha")!=PAGES_SHA or record.get("prior_image")!=PRIOR_IMAGE
                or record.get("image_verified") is not True or record.get("isolated_runtime_pass") is not True
                or image_id(ROLLBACK_TAG)!=PRIOR_IMAGE or image_id(CANDIDATE_TAG)!=record.get("candidate_image")):
            raise ValueError("qualified candidate receipt")
        previous=inspect_sdk_image(PRIOR_IMAGE);built=image_id(CANDIDATE_TAG)
        info=verify_derived(built,previous)
        if (info["pwa"]!=record.get("new_pwa") or info["sw_sha256"]!=record.get("new_sw_sha256") or
                info["manifest_sha256"]!=record.get("new_manifest_sha256")):
            raise ValueError("qualified image changed")
        env_hash=digest(env)
        record.update(status="ACTIVATING");sdk_journal(record)
        phase="FRONTEND_ACTIVATION"
        try:
            docker("tag",built,CANONICAL_TAG)
            if image_id(CANONICAL_TAG)!=built:raise ValueError("candidate tag")
            compose_frontend(active,env,project)
            phase="POST_VERIFY"
            cid=wait_runtime(active,env,project,baseline,volume,env_hash,built,CSP_AFTER)
            value=docker("exec",cid,"node","-e",NODE_VERIFY,C["source_sha"],seconds=120,maxbytes=4096).stdout
            if json.loads(value)!=info:raise ValueError("active PWA inventory")
            # Exact local proxy path confirms served manifest and generation.
            raw=bounded(["/usr/bin/curl","--silent","--show-error","--fail","--max-time","8","--noproxy","*",
                "--resolve",DOMAIN+":443:127.0.0.1","https://"+DOMAIN+"/pwa-build.json"],seconds=12,maxbytes=2*1024*1024).stdout
            if hashlib.sha256(raw).hexdigest()!=info["manifest_sha256"]:raise ValueError("live PWA manifest")
            record.update(status="SUCCESS",environment_preserved=True,db_volume_preserved=True,nonfrontend_runtime_preserved=True,
                signed_source_preserved=True,frontend_id=cid)
        except Exception:
            record["failure_stage"]=phase
            try:
                docker("tag",PRIOR_IMAGE,CANONICAL_TAG)
                if image_id(CANONICAL_TAG)!=PRIOR_IMAGE:raise ValueError("rollback tag")
                compose_frontend(active,env,project)
                wait_runtime(active,env,project,baseline,volume,env_hash,PRIOR_IMAGE,CSP_AFTER)
                record.update(status="ROLLED_BACK")
            except Exception:record.update(status="RECONCILE_REQUIRED")
        sdk_journal(record);return record

def sdk_status():
    if not SDK_RECEIPT.exists():return {"status":"NOT_STARTED"}
    safe(SDK_RECEIPT)
    return read_metadata(SDK_RECEIPT)
'''

def start(control,raw,approval=None,test_proof=None,mode="status"):
    try:
        c,_=series.configured_candidate(raw)
        if mode not in {"build","apply","status"}:raise ValueError("mode")
        if mode!="status":authorized(test_proof,approval)
        pins={"C":c,"IDENTITY":series.TARGET_IDENTITY,"PUBLIC_SHA":csp.PUBLIC_SHA,
            "SOURCE_BLOBS":csp.SOURCE_BLOBS,"BEFORE_SHA":csp.BEFORE_SHA,"AFTER_SHA":csp.AFTER_SHA,
            "EXPECTED_WORKER":series.EXPECTED_WORKER,"APPROVED_OLD_IMAGE":csp.APPROVED_OLD_IMAGE,
            "CSP_BEFORE":csp.CSP_BEFORE,"CSP_AFTER":csp.CSP_AFTER,"PUBLIC_HEAD":PUBLIC_HEAD,"PAGES_SHA":PAGES_SHA,
            "PATCHES":PATCHES,"OLD_BLOBS":OLD_BLOBS,"NEW_BLOBS":NEW_BLOBS,"LOCK_BLOB":LOCK_BLOB,
            "PACKAGE_BLOB":PACKAGE_BLOB,"PRIOR_IMAGE":PRIOR_IMAGE}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        def watch():
            try:
                script=prefix+recovery.recovery_paths(prior.COMMON)+csp.REMOTE+REMOTE+"\nprint(json.dumps(sdk_"+mode+"(),separators=(\",\",\":\")))\n"
                value=json.loads(prior.transport_for(control).call(recovery.fixed_command(script),b"",1000 if mode=="build" else 400))
                recovery.publish("BRIDGE_ADSGRAM_SDK_BUILD",value)
            except Exception:print("BRIDGE_ADSGRAM_SDK_UNKNOWN_NO_RETRY",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:print("BRIDGE_ADSGRAM_SDK_BLOCKED_NO_MUTATION",flush=True)
