import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const root = new URL("../../../frontend/", import.meta.url);
const source = path => readFileSync(new URL(path, root), "utf8");
const moduleSource = compileTestSnippet(source("src/lib/publicError.ts")
  .replace(/^import .*$/gm, "").replace(/^export /gm, ""));
const preparedSource = source("src/lib/preparedFileDownload.ts");
const journalErrorSource = compileTestSnippet(preparedSource.slice(preparedSource.indexOf("export const JOURNAL_EXPORT_ERROR_KEYS"), preparedSource.indexOf("\n}", preparedSource.indexOf("export function journalExportErrorCode")) + 2).replace(/^export /gm, ""));
class ApiError extends Error {
  constructor(status) {
    super("Request failed");
    this.status = status;
    this.requestId = "test-request";
  }
}
const cases = online => runInNewContext(
  journalErrorSource + "\n" + moduleSource + "\n({ mapErrorToUi, publicApiErrorMessage });", { ApiError, Error, navigator: { onLine: online } },
);
const catalog = path => JSON.parse(source(path));
const localeFiles = readdirSync(new URL("public/locale/", root))
  .filter(path => path.endsWith(".json")).map(path => "public/locale/" + path);
localeFiles.push("src/lib/portuguese-brazil.json");

test("suspected offline never erases the operation-specific message or HTTP/abort identity", () => {
  for (const signal of [true, false]) {
    const { mapErrorToUi } = cases(signal);
    const domain = mapErrorToUi(new Error("NOT_CONFIGURED"), "operation.failure");
    assert.equal(domain.kind, "unknown");
    assert.equal(domain.i18nKey, "operation.failure");
    assert.equal(mapErrorToUi(new ApiError(418), "operation.failure").i18nKey, "operation.failure");
    assert.equal(mapErrorToUi({name:"AbortError"}).severity, "silent");
    for (const [status, kind] of [[400,"validation"],[401,"auth"],[403,"permission"],[404,"not_found"],
      [408,"server"],[409,"conflict"],[422,"validation"],[429,"rate_limit"],[503,"server"]]) {
      const result = mapErrorToUi(new ApiError(status));
      assert.equal(result.kind, kind);
      assert.equal(result.requestId, "test-request");
    }
  }
});

test("actual translated fetch/timeout notices do not blame the user's internet", () => {
  assert.equal(localeFiles.length, 22);
  for (const file of localeFiles) {
    const dictionary = catalog(file);
    const t = key => dictionary[key] ?? key;
    const unavailable = dictionary["common.service_temporarily_unavailable"];
    assert.ok(unavailable, file);
    assert.notEqual(unavailable, dictionary["common.offline"], file);
    assert.notEqual(unavailable, dictionary["error.fallback_offline"], file);
    for (const signal of [true, false]) {
      const { mapErrorToUi, publicApiErrorMessage } = cases(signal);
      for (const error of [{name:"TimeoutError"}, new TypeError("Failed to fetch"),
        {name:"AbortError", cause:{name:"TimeoutError"}}]) {
        assert.equal(mapErrorToUi(error).kind, "network", file);
        assert.equal(publicApiErrorMessage(error,t), unavailable, file);
      }
      assert.equal(publicApiErrorMessage({name:"AbortError"},t), "", file);
    }
  }
});

test("checkout errors are not also announced by the background Shop", () => {
  const shop = source("src/features/browser-shop/BrowserShopPage.tsx");
  assert.match(shop, /!checkout && localError \? <section className="efhc-shop-landing_notice is-error"/);
  assert.match(shop, /localError \? <section id="checkoutError"[^>]+role="alert"/);
});

test("Admin Tasks hides previous page notices while the editor is open", () => {
  const tasks = source("src/pages/admin/tasks.tsx");
  assert.match(tasks, /!editorMode && message \? <div className="efhc-admin-task-toast"/);
  for (const action of ["openCreate", "openEdit"]) {
    assert.match(tasks, new RegExp("function " + action + "[^{]+\\{\\s*setMessage\\(null\\)"));
  }
  assert.match(source("src/components/admin/AdminTasksEditorPanel.tsx"), /localError \? <div [^>]+role="alert"/);
});

test("USER Tasks keeps one result notice, outside an open ad dialog", () => {
  const tasks = source("src/pages/tasks.tsx");
  assert.ok(!/ctx\.toast\(text,/.test(tasks), "duplicate global toast beside the page notice");
  assert.match(tasks, /!adOpen && message \? <GameNotice[^>]+announce/);
  assert.match(source("src/components/ui/GameShell.tsx"), /role=\{props\.announce \? "status" : undefined\}/);
  assert.match(tasks, /className="efhc-short-notice-message" role="alert" aria-atomic="true">\s*\{message\}/);
  const watch = tasks.slice(tasks.indexOf("const watchAd ="), tasks.indexOf("const closeAdResult"));
  assert.doesNotMatch(watch.slice(0, watch.indexOf("catch (error: unknown)")), /setAdOpen\(true\)/);
  assert.equal((watch.match(/setAdOpen\(true\)/g) || []).length, 1);
  assert.match(tasks, /const closeAdResult\s*=\s*React\.useCallback\(\(\): void =>\s*\{\s*setAdOpen\(false\);\s*setMessage\(null\);\s*\}, \[\]\);/);
});
