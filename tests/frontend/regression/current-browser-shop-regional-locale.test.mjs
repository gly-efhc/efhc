import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const root = new URL("../../../frontend/src/", import.meta.url);
const localeSource = readFileSync(new URL("lib/portal/shopPresentationLocale.ts", root), "utf8");
const { appendShopPresentationLocale, parsePortugueseShopLocale } = runInNewContext(
  stripTypeScriptTypes(localeSource.replace(/^export /gm, "")) +
  "\n({ appendShopPresentationLocale, parsePortugueseShopLocale });", { URL },
);

test("regional Shop handoff preserves checkout location, original query bytes, and token fragment", () => {
  const url = "https://shop.example/efhc/browser-shop/?sku=x&method=TON&name=a%20b#token=original%2Bid";
  assert.equal(appendShopPresentationLocale(url, "nl"),
    "https://shop.example/efhc/browser-shop/?sku=x&method=TON&name=a%20b&shopLocale=nl#token=original%2Bid");
  assert.equal(parsePortugueseShopLocale("nl"), null);
  assert.equal(appendShopPresentationLocale(url, "pt-BR"),
    "https://shop.example/efhc/browser-shop/?sku=x&method=TON&name=a%20b&shopLocale=pt-BR#token=original%2Bid");
  assert.equal(appendShopPresentationLocale("https://shop.example/browser-shop#token=opaque", "pt-PT"),
    "https://shop.example/browser-shop?shopLocale=pt-PT#token=opaque");
});

test("Shop hint rejects unsupported display values on canonical HTTPS Shop paths", () => {
  assert.equal(parsePortugueseShopLocale("pt-PT"), "pt-PT");
  assert.equal(parsePortugueseShopLocale("pt-BR"), "pt-BR");
  for (const value of [null, "pt", "BR", "pt-br", "en", "", undefined]) {
    assert.equal(parsePortugueseShopLocale(value), null);
    assert.equal(appendShopPresentationLocale("https://shop.example/browser-shop", value), "https://shop.example/browser-shop");
  }
  for (const url of [
    "http://shop.example/browser-shop", "https://shop.example/other",
    "https://user@shop.example/browser-shop", "https://shop.example/browser-shop?shopLocale=pt-PT",
    "not an absolute URL",
  ]) assert.equal(appendShopPresentationLocale(url, "pt-BR"), url);
});
