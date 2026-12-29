import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const root = new URL("../../../frontend/src/", import.meta.url);
const localeSource = readFileSync(new URL("lib/portal/shopPresentationLocale.ts", root), "utf8");
const { appendShopPresentationLocale, parsePortugueseShopLocale } = runInNewContext(
  compileTestSnippet(localeSource.replace(/^export /gm, "")) +
  "\n({ appendShopPresentationLocale, parsePortugueseShopLocale });", { URL },
);

test("regional Shop handoff preserves checkout location, original query bytes, and token fragment", () => {
  const url = "https://shop.example/efhc/shop/?sku=x&method=TON&name=a%20b#token=original%2Bid";
  const locales = ["en", "da", "nl", "fil", "fr", "de", "hi", "id", "it", "ja", "ko", "ms", "pl", "ru", "es", "sw", "th", "tr", "uk", "vi", "pt-PT", "pt-BR"];
  assert.equal(locales.length, 22);
  for (const locale of locales) assert.equal(appendShopPresentationLocale(url, locale), `https://shop.example/efhc/shop/?sku=x&method=TON&name=a%20b&shopLocale=${locale}#token=original%2Bid`);
  const launcher = readFileSync(new URL("queries/useShopLauncher.ts", root), "utf8");
  const app = readFileSync(new URL("pages/_app.tsx", root), "utf8");
  const page = readFileSync(new URL("features/browser-shop/BrowserShopPage.tsx", root), "utf8");
  assert.match(launcher, /lang === "pt" \? portugueseLocale \?\? "pt-PT" : lang/);
  assert.match(app, /const preferredLang: Lang = entry && entry !== "pt-PT" && entry !== "pt-BR" \? entry : storedPreferredLang/);
  assert.match(app, /shopVariant \?\? preferredPortugueseLocale/);
  assert.match(page, /!checkout && handoffErrorKey && !localError \? <section[^\n]+t\(handoffErrorKey\)/);
  assert.equal(appendShopPresentationLocale(url, "nl"),
    "https://shop.example/efhc/shop/?sku=x&method=TON&name=a%20b&shopLocale=nl#token=original%2Bid");
  assert.equal(parsePortugueseShopLocale("nl"), null);
  assert.equal(appendShopPresentationLocale(url, "pt-BR"),
    "https://shop.example/efhc/shop/?sku=x&method=TON&name=a%20b&shopLocale=pt-BR#token=original%2Bid");
  assert.equal(appendShopPresentationLocale("https://shop.example/shop#token=opaque", "pt-PT"),
    "https://shop.example/shop?shopLocale=pt-PT#token=opaque");
});

test("Shop hint rejects unsupported display values on canonical HTTPS Shop paths", () => {
  assert.equal(parsePortugueseShopLocale("pt-PT"), "pt-PT");
  assert.equal(parsePortugueseShopLocale("pt-BR"), "pt-BR");
  for (const value of [null, "pt", "BR", "pt-br", "en-US", "ar", "", undefined]) {
    assert.equal(parsePortugueseShopLocale(value), null);
    assert.equal(appendShopPresentationLocale("https://shop.example/shop", value), "https://shop.example/shop");
  }
  for (const url of [
    "http://shop.example/shop", "https://shop.example/other",
    "https://user@shop.example/shop", "https://shop.example/shop?shopLocale=pt-PT",
    "not an absolute URL",
  ]) assert.equal(appendShopPresentationLocale(url, "pt-BR"), url);
});

// The compatibility document redirects exactly once, retaining the protected
// fragment byte-for-byte. It never exchanges the grant itself.
test("legacy Shop entry retains the one-time key and moves to the canonical app base path", () => {
  const src = readFileSync(new URL("lib/portal/shopPath.ts", root), "utf8");
  const redirect = runInNewContext(compileTestSnippet(src.replace(/^export /gm, "")) + "\nlegacyShopRedirectPath;");
  assert.equal(redirect("/shop", "/efhc", "?shopLocale=pt-BR&name=a%20b", "#token=a%2Bb"), "/efhc/shop/?shopLocale=pt-BR&name=a%20b#token=a%2Bb");
  assert.equal(redirect("/shop/profile", "", "", "#token=abc"), "/shop/profile/#token=abc");
  assert.throws(() => redirect("//evil.example", "", "", ""));
  assert.throws(() => redirect("/shop", "//evil.example", "", ""));
  assert.equal(appendShopPresentationLocale("https://shop.example/efhc/browser-shop/#token=opaque", "ru"), "https://shop.example/efhc/browser-shop/?shopLocale=ru#token=opaque");
  for (const file of ["pages/shop.tsx", "pages/shop/profile.tsx", "pages/shop/orders.tsx"]) {
    assert.match(readFileSync(new URL(file, root), "utf8"), /features\/browser-shop\/BrowserShopPage/);
  }
  for (const file of ["pages/browser-shop.tsx", "pages/browser-shop/profile.tsx", "pages/browser-shop/orders.tsx"]) {
    assert.match(readFileSync(new URL(file, root), "utf8"), /LegacyShopRedirect/);
  }
});
