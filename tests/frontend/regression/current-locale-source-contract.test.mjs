import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { stripTypeScriptTypes } from "node:module";
import { runInNewContext } from "node:vm";

const root = new URL("../../../frontend/", import.meta.url);
test("All supported public languages and frozen FAQ assets pass the source release gate", () => {
  const run = spawnSync(process.execPath, ["src/reconstruction/pages_ci/verify-production-assets.mjs"], {
    cwd: root, encoding: "utf8",
  });
  assert.equal(run.status, 0, run.stdout + run.stderr);
  assert.match(run.stdout, /languages=16/);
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
  return runInNewContext(stripTypeScriptTypes(source.slice(start, end)
    .replace(/^export /gm, "")) + "\n({ resolveTelegramFaqLang, normalizeLang })");
}

test("Telegram FAQ language: all 16 supported codes and regional variants", () => {
  const { resolveTelegramFaqLang } = telegramFaqLanguageResolver();
  for (const lang of ["en", "ru", "uk", "de", "fr", "es", "it", "tr", "pl", "da", "hi", "id", "sw", "pt", "ko", "ja"]) {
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
  for (const value of [undefined, null, "", " ", "ar", "zh-CN", "nl", "be", "he", "vi", "russian", "deutsch", "ru-", "ru--RU", "ptBR", 123, {}]) {
    assert.equal(resolveTelegramFaqLang(value), "en", String(value));
  }
});

test("Telegram FAQ language: does not alter the existing general locale resolver", () => {
  const { resolveTelegramFaqLang, normalizeLang } = telegramFaqLanguageResolver();
  assert.equal(normalizeLang("ar"), "ru");
  assert.equal(resolveTelegramFaqLang("ar"), "en");
  assert.equal(normalizeLang("de-DE"), "de");
});
