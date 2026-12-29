import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync, readdirSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import { runInNewContext } from "node:vm";

const root = new URL("../../../frontend/", import.meta.url);
test("All supported public languages and frozen FAQ assets pass the source release gate", () => {
  const run = spawnSync(process.execPath, ["src/reconstruction/pages_ci/verify-production-assets.mjs"], {
    cwd: root, encoding: "utf8",
  });
  assert.equal(run.status, 0, run.stdout + run.stderr);
  assert.match(run.stdout, /languages=21/);
});

test("Serwist is the only persistent cache for public locale dictionaries", () => {
  const source = readFileSync(new URL("src/lib/i18n.ts", root), "utf8");
  assert.doesNotMatch(source, /localStorage|sessionStorage|localeChecksum/);
  assert.match(source, /fetch\(publicAssetPath\(/);
  const sourceMetadata = JSON.parse(readFileSync(new URL("public/pwa-build.json", root), "utf8"));
  for (const key of ["cache_limits", "locale_checksums", "faq_checksums", "precache"]) {
    assert.equal(Object.hasOwn(sourceMetadata, key), false);
  }
});

function telegramFaqLanguageResolver() {
  const source = readFileSync(new URL("src/lib/i18n.ts", root), "utf8");
  const start = source.indexOf("export type Lang =");
  const end = source.indexOf("export type Dict =");
  assert.ok(start >= 0 && end > start);
  return runInNewContext(compileTestSnippet(source.slice(start, end)
    .replace(/^export /gm, "")) + "\n({ resolveTelegramFaqLang, normalizeLang })");
}

test("Telegram FAQ language: all supported codes and regional variants", () => {
  const { resolveTelegramFaqLang } = telegramFaqLanguageResolver();
  for (const lang of ["en", "ru", "uk", "de", "fr", "es", "it", "tr", "pl", "da", "hi", "id", "sw", "pt", "ko", "ja", "vi", "ms", "th", "fil", "nl"]) {
    assert.equal(resolveTelegramFaqLang(lang), lang);
    assert.equal(resolveTelegramFaqLang(`${lang.toUpperCase()}-XX`), lang);
  }
  assert.equal(resolveTelegramFaqLang("pt-BR"), "pt");
  assert.equal(resolveTelegramFaqLang("  uk-UA  "), "uk");
  assert.equal(resolveTelegramFaqLang("zh-Hant-TW"), "en");
  assert.equal(resolveTelegramFaqLang("pt_BR"), "pt");
});

test("Telegram FAQ language: missing, unsupported and malformed codes fall back to English", () => {
  const { resolveTelegramFaqLang } = telegramFaqLanguageResolver();
  for (const value of [undefined, null, "", " ", "ar", "zh-CN", "be", "he", "russian", "deutsch", "ru-", "ru--RU", "ptBR", 123, {}]) {
    assert.equal(resolveTelegramFaqLang(value), "en", String(value));
  }
});

test("Regional tags select the same app and FAQ language", () => {
  const { resolveTelegramFaqLang, normalizeLang } = telegramFaqLanguageResolver();
  for (const lang of ["vi", "ms", "th", "fil", "nl"]) {
    for (const code of [lang, `${lang.toUpperCase()}-XX`, `${lang}_XX`]) {
      assert.equal(normalizeLang(code), lang);
      assert.equal(resolveTelegramFaqLang(code), lang);
    }
  }
});

test("Telegram FAQ language: does not alter the existing general locale resolver", () => {
  const { resolveTelegramFaqLang, normalizeLang } = telegramFaqLanguageResolver();
  assert.equal(normalizeLang("ar"), "ru");
  assert.equal(resolveTelegramFaqLang("ar"), "en");
  assert.equal(normalizeLang("de-DE"), "de");
});


// Exercise the actual route-owned hook with a minimal hook lifecycle and SDK
// event double; no browser, account, storage, or network access is needed.
function telegramFaqEntryHarness(initialPath, initialTelegram) {
  const source = readFileSync(new URL("src/pages/_app.tsx", root), "utf8");
  const start = source.indexOf("function useTelegramFaqEntryLang(");
  const end = source.indexOf("export function reportWebVitals(", start);
  assert.ok(start >= 0 && end > start);
  let telegram = initialTelegram, state = null, ref, dependency, cleanup;
  const listeners = new Set();
  const hook = runInNewContext(compileTestSnippet(source.slice(start, end)) + "\nuseTelegramFaqEntryLang", {
    useRef: initial => ref ??= { current: initial },
    useState: () => [state, next => { state = next; }],
    useBeforePaintEffect: (effect, [path]) => {
      if (dependency === path) return;
      cleanup?.();
      dependency = path;
      cleanup = effect();
    },
    document: { querySelector: () => ({
      addEventListener: (event, fn) => { assert.equal(event, "load"); listeners.add(fn); },
      removeEventListener: (event, fn) => { assert.equal(event, "load"); listeners.delete(fn); },
    }) },
    getTelegramInitData: () => telegram?.initData ?? null,
    getTelegramUser: () => telegram?.user ?? null,
    getTelegramLang: () => telegram?.user?.language_code ?? null,
    resolveTelegramFaqLang: telegramFaqLanguageResolver().resolveTelegramFaqLang,
  });
  const render = path => { hook(path); return hook(path); };
  return {
    initial: render(initialPath), render,
    loadSdk(next) { telegram = next; for (const listener of listeners) listener(); },
    listenerCount: () => listeners.size,
  };
}

test("Telegram FAQ entry: temporary locale, browser and internal navigation remain unchanged", () => {
  const direct = telegramFaqEntryHarness("/faq", { initData: "entry", user: { language_code: "uk-UA" } });
  assert.equal(direct.initial, "uk");
  assert.equal(direct.render("/wallet"), null);
  assert.equal(direct.listenerCount(), 0);
  assert.equal(direct.render("/faq"), null);
  const internal = telegramFaqEntryHarness("/", { user: { language_code: "de" } });
  assert.equal(internal.render("/faq"), null);
  const browser = telegramFaqEntryHarness("/faq", { platform: "unknown" });
  assert.equal(browser.initial, null);
  const fallback = telegramFaqEntryHarness("/faq", { initData: "entry" });
  assert.equal(fallback.initial, "en");
});

test("Telegram FAQ entry: late SDK load applies only to the initial FAQ visit", () => {
  const direct = telegramFaqEntryHarness("/faq", null);
  assert.equal(direct.initial, null);
  direct.loadSdk({ user: { language_code: "pt-BR" } });
  assert.equal(direct.render("/faq"), "pt");
  const departed = telegramFaqEntryHarness("/faq", null);
  assert.equal(departed.render("/"), null);
  departed.loadSdk({ user: { language_code: "ja" } });
  assert.equal(departed.render("/faq"), null);
});

test("Telegram FAQ entry: existing i18n consumes the temporary locale without persisting it", () => {
  const app = readFileSync(new URL("src/pages/_app.tsx", root), "utf8");
  const faq = readFileSync(new URL("src/pages/faq.tsx", root), "utf8");
  const hook = app.slice(app.indexOf("function useTelegramFaqEntryLang("), app.indexOf("export function reportWebVitals("));
  assert.match(app, /const lang = useTelegramFaqEntryLang\(router\.pathname\) \?\? \(entry === "nl" \? "nl" : inheritedShopLocale \? "pt" : preferredLang\)/);
  assert.match(app, /loadDict\(lang\)/);
  assert.match(app, /<Layout[\s\S]*?lang=\{lang\}/);
  assert.match(app, /saveSettingsAsync\(settings\)/);
  assert.doesNotMatch(hook, /saveSettings|setSettings|localStorage|sessionStorage|CloudStorage/);
  assert.match(faq, /useFaqCatalog\(ctx\.lang\)/);
});


test("Activ, VIP, and MAX indicators use the exact canonical captions in every app locale", () => {
  const invariant = {
    "profile.activ_badge": "Activ", "profile.active_badge": "Activ",
    "profile.vip_badge": "VIP", "admin.vip": "VIP",
    "exchange.max": "MAX", "withdraw.max": "MAX",
  };
  const locales = ["da","de","en","es","fil","fr","hi","id","it","ja","ko","ms","nl","pl","pt","ru","sw","th","tr","uk","vi"];
  for (const locale of locales) {
    const dict = JSON.parse(readFileSync(new URL(`public/locale/${locale}.json`, root), "utf8"));
    for (const [key, label] of Object.entries(invariant)) assert.equal(dict[key], label, `${locale} ${key}`);
  }
});

test("User panel identifiers and energy units stay canonical in all locales", () => {
  const languages = readdirSync(new URL("public/locale/", root))
    .filter(file => file.endsWith(".json")).map(file => file.slice(0, -5));
  assert.equal(languages.length, 21);
  for (const lang of languages) {
    const dict = JSON.parse(readFileSync(new URL("public/locale/" + lang + ".json", root), "utf8"));
    assert.match(dict["panels.invalid_public_id"], /PNL/, lang);
    assert.equal(dict["energy.kwh_suffix_spaced"], " kWh", lang);
    assert.match(dict["panels.generated_kwh"], /kWh/, lang);
    assert.match(dict["portal.browser_shop.ready_packages_title"], /EFHCm/, lang);
    assert.equal(Object.hasOwn(dict, "profile.wallet_section_note"), false, lang);
  }
  const panels = readFileSync(new URL("src/pages/panels.tsx", root), "utf8");
  assert.doesNotMatch(panels, /kWh\/[сc]/);
  assert.match(panels, /kWh\/s/);
});

test("Portuguese UI region follows explicit country before the first IP hint", () => {
  const source = readFileSync(new URL("src/lib/preferredCountry.ts", root), "utf8");
  const resolve = runInNewContext(compileTestSnippet(source.replace(/^import .*\n/m, "")
    .replace(/^export /gm, "")) + "\nresolvePortugueseUiLocale");
  for (const [lang, saved, manual, hint, expected] of [
    ["pt", null, false, "BR", "pt-BR"],
    ["pt", null, false, "PT", "pt-PT"],
    ["pt", null, false, "XX", "pt-PT"],
    ["pt", null, false, null, "pt-PT"],
    ["pt", "PT", true, "BR", "pt-PT"],
    ["pt", "BR", true, "PT", "pt-BR"],
    ["pt", null, true, "BR", "pt-PT"],
    ["pt", "US", true, "BR", "pt-PT"],
    ["ru", "BR", true, "BR", null],
    ["en", null, false, "BR", null],
  ]) assert.equal(resolve(lang, saved, manual, hint), expected);
});

test("Both complete Portuguese UI catalogs use the same keys and interpolation parameters", () => {
  const base = JSON.parse(readFileSync(new URL("public/locale/pt.json", root), "utf8"));
  const regional = JSON.parse(readFileSync(new URL("src/lib/portuguese-brazil.json", root), "utf8"));
  assert.equal(base["profile.settings_title"], "Definições");
  assert.equal(regional["profile.settings_title"], "Configurações");
  assert.equal(regional["wallet.connection_waiting"], "Aguardando confirmação na carteira…");
  assert.deepEqual(Object.keys(regional).sort(), Object.keys(base).sort());
  const tokens = value => [...value.matchAll(/\{\{?[a-z0-9_]+\}\}?/gi)].map(match => match[0]).sort();
  for (const [key, value] of Object.entries(regional)) {
    assert.equal(typeof base[key], "string", key);
    assert.ok(typeof value === "string", key);
    assert.equal(value.length === 0, base[key].length === 0, key);
    assert.deepEqual(tokens(value), tokens(base[key]), key);
  }
});
