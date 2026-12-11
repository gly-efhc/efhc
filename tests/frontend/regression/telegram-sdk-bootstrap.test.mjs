import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";

test("Telegram SDK initializes synchronously before application scripts", () => {
  const source = readFileSync(new URL("../../../frontend/src/pages/_document.tsx", import.meta.url), "utf8");
  const sdk = '<script src="https://telegram.org/js/telegram-web-app.js" />';
  assert.equal(source.split("telegram-web-app.js").length, 2);
  const firstScript = source.indexOf("<script");
  assert.ok(firstScript > source.indexOf("<Head>"));
  assert.equal(source.indexOf(sdk), firstScript);
  assert.ok(firstScript < source.indexOf("<NextScript"));
});
