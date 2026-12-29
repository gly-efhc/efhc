import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const locales = new URL("../../../frontend/public/locale/", import.meta.url);
const files = readdirSync(locales).filter(name => name.endsWith(".json"));
const read = name => JSON.parse(readFileSync(new URL(name, locales), "utf8"));
const ru = read("ru.json");

test("Notification actions and units stay distinct in every language", () => {
  assert.equal(files.length, 21);
  assert.equal(ru["history.export_error"], "Не удалось сохранить историю операций.");
  assert.equal(ru["history.load_error"], "Не удалось загрузить историю операций.");
  for (const file of files) {
    const d = read(file);
    assert.ok(d["history.export_error"] && d["history.load_error"], file);
    assert.notEqual(d["history.export_error"], d["history.load_error"], file);
    assert.equal(d["profile.error_history"], d["history.load_error"], file);
    assert.match(d["exchange.amount_invalid_detail"], /kWh/, file);
    assert.match(d["withdraw.amount_invalid_range"], /EFHCm/, file);
    assert.match(d["portal.browser_shop.efhc_purchase_failed"], /VIP NFT/, file);
    assert.match(d["profile.avatar_url_invalid"], /https:\/\//, file);
    assert.ok(d["pwa.clear_public_failed"], file);
    assert.ok(!Object.hasOwn(d, "pwa.clear_public_release"), file);
  }
});

test("Translated HTTP and action errors retain priority over last-resort copy", () => {
  class ApiError extends Error {
    constructor(status) { super("request"); this.status = status; }
  }
  const { publicApiErrorMessage, mapErrorToUi } = sourceRuntime({
    overrides: { "./api": { ApiError } },
  }).load("lib/publicError");
  for (const file of files) {
    const dict = read(file);
    for (const [status, kind] of [[401,"auth"],[403,"permission"],[404,"not_found"],
      [409,"conflict"],[429,"rate_limit"],[500,"server"],[422,"validation"],
      [0,"network"],[null,"unknown"]]) {
      const error = status ? new ApiError(status) : status === 0 ? new TypeError("Failed to fetch") : null;
      const ui = mapErrorToUi(error, "history.export_error");
      assert.equal(ui.kind, kind);
      const key = kind === "network" ? "common.service_temporarily_unavailable" :
        kind === "rate_limit" ? "common.try_later" :
        kind === "unknown" ? "common.load_error" : "error.fallback_" + kind;
      assert.ok(dict[key], file + key);
      assert.equal(ui.fallbackText, ru[key]);
      assert.equal(publicApiErrorMessage(error, k => dict[k], "history.export_error"), dict[ui.i18nKey]);
      assert.equal(publicApiErrorMessage(error, k => k === key ? dict[k] : k, "history.export_error"), dict[key]);
    }
  }
});

test("A failed release check retains reset failure and releases the maintenance hold", async () => {
  const { compileTestSnippet } = await import("../helpers/test-compiler.mjs");
  const { runInNewContext } = await import("node:vm");
  const source = readFileSync(new URL("../../src/components/profile/ProfileSettingsDialog.tsx", locales), "utf8");
  const start = source.indexOf("async function clearPublicCache()");
  const end = source.indexOf("\n  return (", start);
  assert.ok(start > 0 && end > start);
  const code = compileTestSnippet(source.slice(start, end));
  for (const [reason, expected] of [
    ["RELEASE_CHECK", null], ["BUSY", "pwa.clear_public_busy"],
    ["INSTALLING", "pwa.clear_public_updating"], ["TIMEOUT", "pwa.clear_public_restart"],
  ]) {
    let attempted = 0, released = 0, outcome, detail;
    await runInNewContext(code + "\nclearPublicCache()", {
      Error, clearing: false, queryClient: {}, navigator: { onLine: true, serviceWorker: { controller: {} } },
      holdPwaActivationDuringMaintenance: () => () => released++,
      resetEfHcApplication: async () => { attempted++; throw new Error("EFHC_RESET_" + reason); },
      setClearing: () => {}, setClearOutcome: v => outcome = v, setClearReason: v => detail = v,
    });
    assert.deepEqual([attempted, released, outcome, detail], [1, 1, "failed", expected]);
  }
});

test("A browser hint cannot determine request failure; HTTP responses take precedence", () => {
  class ApiError extends Error {
    constructor(status) { super("Failed to fetch"); this.status = status; }
  }
  assert.equal(ru["common.offline"], "Нет подключения к интернету.");
  assert.equal(ru["error.fallback_offline"], "Не удалось подключиться. Проверьте интернет.");
  for (const onLine of [true, false, undefined]) {
    const { publicApiErrorMessage: display } = sourceRuntime({
      navigator: { onLine }, overrides: { "./api": { ApiError } },
    }).load("lib/publicError");
    for (const file of files) {
      const dict = read(file);
      const t = key => dict[key];
      const expected = t("common.service_temporarily_unavailable");
      assert.equal(display(new TypeError("Failed to fetch"), t), expected, file);
      assert.equal(display(new DOMException("request failed", "NetworkError"), t), expected, file);
      assert.equal(display(new ApiError(401), t), t("common.session_expired"), file);
      assert.equal(display(new ApiError(429), t), t("common.try_later"), file);
      for (const status of [500, 502, 503, 504]) {
        assert.equal(display(new ApiError(status), t), t("common.service_temporarily_unavailable"), file);
      }
    }
  }
});

test("Leaving a screen is silent even offline, while real timeouts stay visible", () => {
  const controller = new AbortController();
  controller.abort();
  const timeout = new DOMException("DEMO_API_TIMEOUT", "TimeoutError");
  for (const onLine of [true, false]) {
    const { publicApiErrorMessage: display, mapErrorToUi } = sourceRuntime({
      navigator: { onLine }, overrides: { "./api": { ApiError: class extends Error {} } },
    }).load("lib/publicError");
    for (const error of [controller.signal.reason, { name: "CancelledError" }]) {
      assert.equal(mapErrorToUi(error).retryable, false);
      assert.equal(display(error, () => assert.fail("cancel must bypass translation")), "");
    }
    for (const error of [timeout, new DOMException("Request timed out", "AbortError"),
      { name: "AbortError", cause: timeout }]) {
      assert.equal(display(error, key => ru[key]), ru["common.service_temporarily_unavailable"]);
    }
  }
});
