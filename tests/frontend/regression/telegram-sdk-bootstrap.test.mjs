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

test("signed Telegram entry takes precedence and shares one in-flight proof request", () => {
  const source = readFileSync(new URL("../../../frontend/src/auth/AuthSessionProvider.tsx", import.meta.url), "utf8");
  assert.match(source, /if \(signedTelegramData\) \{\s*bootstrapTelegram\(\);\s*return;/);
  assert.match(source, /if \(telegramLoginFlight\.current\) return telegramLoginFlight\.current;/);
  assert.match(source, /telegramBootstrapStarted\.current = true;\s*const flight/);
  assert.match(source, /beginDisplayOwnerResolution\(\);\s*clearAuthSession\(\);\s*clearDemoSession\(\);/);
  assert.match(source, /provider: "telegram", global_id: issued\.global_id/);
  assert.match(source, /restoreSession\(\{provider: "telegram", global_id: owner\}\)/);
  assert.match(source, /readAuthSession\(\) \|\| getTelegramInitData\(\) \|\| guestBootstrapStarted\.current/);
});

test("a server session mismatch cannot be recorded as the expected display owner", () => {
  const source = readFileSync(new URL("../../../frontend/src/lib/auth-session-client.ts", import.meta.url), "utf8");
  const guard = source.indexOf('throw new Error("AUTH_SESSION_CONTEXT_MISMATCH")');
  const record = source.indexOf("recordResolvedDisplayOwner(context.global_id, context.provider)");
  assert.ok(guard > 0 && guard < record);
  assert.match(source, /context\.provider !== expected\.provider \|\| context\.global_id !== expected\.global_id/);
  const provider = readFileSync(new URL("../../../frontend/src/auth/AuthSessionProvider.tsx", import.meta.url), "utf8");
  assert.match(provider, /if \(expected && errorCode\(error\) === "AUTH_SESSION_CONTEXT_MISMATCH"\) \{\s*forgetResolvedDisplayOwner\(\);\s*clearAuthSession\(\);/);
  assert.match(provider, /if \(errorCode\(error\) === "AUTH_SESSION_CONTEXT_MISMATCH"\) \{\s*forgetResolvedDisplayOwner\(\);\s*clearAuthSession\(\);/);
});
