import { loadProviderScript } from "../loadScript";
import type { AdProviderClientAdapter, AdsSdkLifecycle, ProviderShowResult } from "../types";

type AdsGramResult = { done: boolean; error: boolean; state?: string; description?: string };
type AdsGramEvent = "onTooLongSession" | "onNonStopShow" | "onBannerNotFound" | "onStart" | "onError" | "onSkip" | "onReward";

declare global {
  interface Window {
    Adsgram?: {
      init(args: { blockId: string; debug?: boolean }): {
        show(): Promise<AdsGramResult>;
        destroy(): void;
        addEventListener(event: AdsGramEvent, callback: () => void): void;
        removeEventListener(event: AdsGramEvent, callback: () => void): void;
      };
    };
  }
}

const ADSGRAM_SDK = "https://sad.adsgram.ai/js/sad.min.js";

async function adsgramDeadline<T>(
  promise: Promise<T>, ms: number, code: string, onTimeout?: () => void,
): Promise<T> {
  let timer: number | undefined;
  try {
    return await Promise.race([
      promise,
      new Promise<T>((_resolve, reject) => {
        timer = window.setTimeout(() => {
          reject(new Error(code));
          try { onTimeout?.(); } catch { /* SDK cleanup cannot alter the result. */ }
        }, ms);
      }),
    ]);
  } finally {
    if (timer !== undefined) window.clearTimeout(timer);
  }
}

export const adsgramClientAdapter: AdProviderClientAdapter = {
  code: "adsgram",
  async show(publicConfig, onLifecycle): Promise<ProviderShowResult> {
    const blockId = String(publicConfig.block_id || "").trim();
    if (!blockId) throw new Error("NOT_CONFIGURED");
    await loadProviderScript(ADSGRAM_SDK, {}, {
      timeoutMs: 8_000,
      isReady: () => typeof window.Adsgram?.init === "function",
    });
    if (!window.Adsgram?.init) throw new Error("SDK_LOAD_FAILED");
    const controller = window.Adsgram.init({
      blockId,
      debug: Boolean(publicConfig.debug),
    });
    const startedAt = Date.now();
    let firstFrame = false, errorEvent = false, mediaCspBlocked = false;
    let skipEvent = false, rewardEvent = false;
    let sdkResult: Partial<AdsGramResult> | null = null;
    let finalLifecycle: AdsSdkLifecycle | undefined;
    const onMediaViolation = (event: SecurityPolicyViolationEvent) => {
      if (event.effectiveDirective === "media-src" && event.disposition === "enforce") {
        mediaCspBlocked = true;
      }
    };
    const lifecycle = (): AdsSdkLifecycle => ({
      source: "adsgram_sdk",
      elapsed_ms: Math.max(0, Math.min(180_000, Date.now() - startedAt)),
      started: firstFrame, sdk_error_event: errorEvent, media_csp_blocked: mediaCspBlocked,
      sdk_skip_event: skipEvent, sdk_reward_event: rewardEvent,
      state: sdkResult?.state === "load" || sdkResult?.state === "render" ||
        sdkResult?.state === "playing" || sdkResult?.state === "destroy" ? sdkResult.state : null,
      done: typeof sdkResult?.done === "boolean" ? sdkResult.done : null,
      error: typeof sdkResult?.error === "boolean" ? sdkResult.error : null,
    });
    // These official events replace the SDK's default Telegram alert. 
    // Start/error/skip/reward listeners are diagnostic only; the official show promise remains the only SDK result used.
    let rejectSdkEvent: (error: Error) => void = () => {};
    const sdkEvent = new Promise<never>((_resolve, reject) => { rejectSdkEvent = reject; });
    const events: [AdsGramEvent, () => void][] = [
      ["onTooLongSession", () => rejectSdkEvent(new Error("PROVIDER_SESSION_EXPIRED"))],
      ["onNonStopShow", () => rejectSdkEvent(new Error("PROVIDER_COOLDOWN"))],
      ["onBannerNotFound", () => rejectSdkEvent(new Error("NO_FILL"))],
      ["onStart", () => { firstFrame = true; }],
      ["onError", () => { errorEvent = true; }],
      ["onSkip", () => { skipEvent = true; }],
      ["onReward", () => { rewardEvent = true; }],
    ];
    let result: AdsGramResult;
    try {
      if (typeof document !== "undefined") document.addEventListener("securitypolicyviolation", onMediaViolation);
      for (const [event, handler] of events) controller.addEventListener(event, handler);
      result = await adsgramDeadline(
        Promise.race([controller.show(), sdkEvent]), 180_000, "PLAYBACK_TIMEOUT", () => controller.destroy(),
      );
      sdkResult = result;
    } catch (error: unknown) {
      if (error && typeof error === "object") sdkResult = error as Partial<AdsGramResult>;
      if (error instanceof Error && ["PLAYBACK_TIMEOUT", "PROVIDER_SESSION_EXPIRED", "PROVIDER_COOLDOWN", "NO_FILL"].includes(error.message)) throw error;
      const failure = error as Partial<AdsGramResult> | null;
      if (failure?.done === false && failure.error === false) throw new Error("USER_SKIPPED");
      if (failure?.state === "load") throw new Error("PROVIDER_ERROR");
      throw new Error("PLAYBACK_FAILED");
    } finally {
      if (typeof document !== "undefined") document.removeEventListener("securitypolicyviolation", onMediaViolation);
      for (const [event, handler] of events) {
        try { controller.removeEventListener(event, handler); } catch { /* Diagnostic cleanup cannot change SDK outcome. */ }
      }
      finalLifecycle = lifecycle();
      try { onLifecycle?.(finalLifecycle); } catch { /* Diagnostic callback cannot change SDK outcome. */ }
    }
    if (result?.done !== true || result.error !== false) {
      throw new Error(result?.error === false ? "USER_SKIPPED" : "PLAYBACK_FAILED");
    }
    return {
      completed: true,
      shown: true,
      payload: { done: true, shown: true, error: false, sdk_lifecycle: finalLifecycle },
    };
  },
};
