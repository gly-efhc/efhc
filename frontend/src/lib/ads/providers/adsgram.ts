import { loadProviderScript } from "../loadScript";
import type { AdProviderClientAdapter, ProviderShowResult } from "../types";

type AdsGramResult = { done: boolean; error: boolean; state?: string };

declare global {
  interface Window {
    Adsgram?: {
      init(args: { blockId: string; debug?: boolean }): {
        show(): Promise<AdsGramResult>;
        destroy(): void;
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
  async show(publicConfig): Promise<ProviderShowResult> {
    await adsgramDeadline(loadProviderScript(ADSGRAM_SDK), 8_000, "SDK_LOAD_FAILED");
    const blockId = String(publicConfig.block_id || "").trim();
    if (!blockId || !window.Adsgram?.init) throw new Error("NOT_CONFIGURED");
    const controller = window.Adsgram.init({
      blockId,
      debug: Boolean(publicConfig.debug),
    });
    let result: AdsGramResult;
    try {
      result = await adsgramDeadline(
        controller.show(), 180_000, "PLAYBACK_TIMEOUT", () => controller.destroy(),
      );
    } catch (error: unknown) {
      if (error instanceof Error && error.message === "PLAYBACK_TIMEOUT") throw error;
      const failure = error as Partial<AdsGramResult> | null;
      if (failure?.done === false && failure.error === false) throw new Error("USER_SKIPPED");
      if (failure?.state === "load") throw new Error("PROVIDER_ERROR");
      // Once show has started, an ambiguous result cannot launch another ad.
      throw new Error("PLAYBACK_FAILED");
    }
    if (result?.done !== true || result.error !== false) {
      throw new Error(result?.error === false ? "USER_SKIPPED" : "PLAYBACK_FAILED");
    }
    return {
      completed: true,
      shown: true,
      payload: { done: true, shown: true, error: false },
    };
  },
};
