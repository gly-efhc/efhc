import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import test from "node:test";
import { runInNewContext } from "node:vm";

const source = (path) => readFileSync(new URL(`../../../frontend/src/${path}`, import.meta.url), "utf8");
function telegramConfirm(WebApp, browserConfirm = () => undefined) {
  const code = source("lib/telegram.ts");
  const slice = (start, end) => code.slice(code.indexOf(start), code.indexOf(end));
  return runInNewContext(stripTypeScriptTypes((
    slice("export function getTelegramWebApp(", "export function isTelegramMiniApp(") +
    slice("export async function telegramConfirm(", "export function telegramAlert(")
  ).replace(/^export /gm, "")) + "\ntelegramConfirm", {
    window: { Telegram: { WebApp }, confirm: browserConfirm }, setTimeout, clearTimeout,
  });
}

test("TEST Telegram waits for explicit OK delivered by the SDK callback", async () => {
  let callback;
  let settled = false;
  const confirm = telegramConfirm({
    initData: "synthetic",
    showConfirm(_msg, cb) { callback = cb; },
  });
  const result = confirm("Confirm", "Detail", true).then((value) => { settled = true; return value; });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(settled, false);
  callback(true);
  callback(false);
  assert.equal(await result, true);
});

test("TEST Telegram denies cancellation, malformed decisions and a failed native popup", async () => {
  for (const choice of [false, undefined, "true"]) {
    const confirm = telegramConfirm({ initData: "synthetic", showConfirm(_msg, cb) { cb(choice); } });
    assert.equal(await confirm("Confirm", undefined, true), false);
  }
  const confirm = telegramConfirm({
    initData: "synthetic",
    showConfirm() { throw new Error("Popup already open"); },
  }, () => true);
  assert.equal(await confirm("Confirm", undefined, true), false);
});

test("ordinary browser confirmation is unchanged", async () => {
  const confirm = telegramConfirm(undefined, (message) => message === "Confirm");
  assert.equal(await confirm("Confirm", undefined, true), true);
  assert.equal(await confirm("Cancel", undefined, true), false);
});

test("confirmed operation is single-flight and never dispatches after cancellation or context change", async () => {
  const code = source("lib/confirmed-operation.ts");
  const run = runInNewContext(stripTypeScriptTypes(code.replace(/^export /gm, "")) + "\nrunConfirmedOperation");
  for (const scenario of ["approve", "cancel", "account", "relogin", "route", "amount", "wallet", "target", "ad", "send"]) {
    let resolveChoice;
    let resolveAd;
    let pendingSend;
    const context = { owner: "A", session: 1, route: "/withdraw", amount: "10.00000000", wallet: "wallet-A", target: "request-A" };
    const before = JSON.stringify(context);
    const valid = () => JSON.stringify(context) === before;
    let calls = 0;
    const invoke = () => run(
      valid,
      () => new Promise((resolve) => { resolveChoice = resolve; }),
      async (beforeSend) => {
        if (scenario === "ad") await new Promise((resolve) => { resolveAd = resolve; });
        if (scenario === "send") await new Promise((resolve) => { pendingSend = resolve; });
        if (beforeSend()) calls++;
      },
    );
    const task = invoke();
    let secondInvoked = false;
    await run(valid, async () => { secondInvoked = true; return true; }, async () => { calls++; });
    assert.equal(secondInvoked, false);
    assert.equal(calls, 0);
    const keys = {account:"owner",relogin:"session",route:"route",amount:"amount",wallet:"wallet",target:"target"};
    if (keys[scenario]) context[keys[scenario]] = "changed";
    resolveChoice(scenario !== "cancel");
    if (scenario === "ad" || scenario === "send") {
      await new Promise((resolve) => setImmediate(resolve));
      context.session++;
      (resolveAd || pendingSend)();
    }
    await task;
    assert.equal(calls, scenario === "approve" ? 1 : 0, scenario);
  }
});

test("TEST transport checks the same confirmation again after asynchronous CSRF", async () => {
  const code = source("demo/transport.ts");
  const transport = stripTypeScriptTypes(code
    .slice(code.indexOf("export async function demoRawRequest("), code.indexOf("export const demoBackendTransport"))
    .replace(/^export /gm, ""));
  for (const path of ["/api/panels/activate", "/api/exchange/convert", "/api/withdraw/request", "/api/withdraw/123/cancel"]) {
    for (const replaceSession of [false, true]) {
      let releaseCsrf;
      let auth = "Bearer synthetic-original";
      const sent = [];
      const request = runInNewContext(transport + "\ndemoRawRequest", {
        normalizeApiPath: (value) => value,
        currentDemoSessionScope: () => "operator",
        getAuthAuthorizationHeader: () => auth,
        sessionCsrf: () => new Promise((resolve) => { releaseCsrf = resolve; }),
        demoApiOrigin: () => "https://fixture.invalid",
        demoFetch: async (url, opts) => { sent.push({ url, opts }); return { status: 200 }; },
        ApiError: class extends Error { constructor({ code }) { super(code); } },
      });
      const originalAuth = auth;
      const pending = request(path, "POST", {
        idempotencyKey: "original-test-key",
        beforeSend: () => auth === originalAuth,
      });
      if (replaceSession) auth = "Bearer synthetic-different-session";
      releaseCsrf("synthetic-csrf");
      if (replaceSession) {
        await assert.rejects(pending, /CONFIRMED_OPERATION_CONTEXT_CHANGED/);
        assert.equal(sent.length, 0);
      } else {
        await pending;
        assert.equal(sent.length, 1);
        assert.equal(sent[0].url, "https://fixture.invalid" + path);
        assert.equal(sent[0].opts.headers.Authorization, originalAuth);
        assert.equal(sent[0].opts.headers["Idempotency-Key"], "original-test-key");
      }
    }
  }
});

test("EFHC TEST coordinator rejects a replaced session even when the account is unchanged", async () => {
  const code = source("hooks/useTestTelegramConfirmation.ts");
  const hookCode = stripTypeScriptTypes(code.slice(code.indexOf("export function")).replace(/^export /gm, ""));
  const operation = stripTypeScriptTypes(source("lib/confirmed-operation.ts").replace(/^export /gm, ""));
  let account = "0000000001";
  let authRevision = 1;
  let onNavigation;
  let pending;
  let sends = 0;
  const hook = runInNewContext(operation + "\n" + hookCode + "\nuseTestTelegramConfirmation", {
    Router: { events: { on(_event, callback) { onNavigation = callback; }, off() {} } },
    useEffect: (effect) => { effect(); },
    useRef: (current) => ({ current }),
    useAuthSessionController: () => ({ status: "authenticated", context: { global_id: account } }),
    isDemoBackendMode: () => true,
    isTelegramConfirmationTest: () => true,
    getAuthAuthorizationHeader: () => "Bearer synthetic-credential",
    getAuthSessionRevision: () => authRevision,
    window: { location: { href: "https://fixture.invalid/efhc/withdraw/" } },
  });
  for (const scenario of ["session", "navigation", "approval"]) {
    const run = hook(account, { amount: "10.00000000" });
    const operationDone = run(
      () => new Promise((resolve) => { pending = resolve; }),
      (current) => current.amount === "10.00000000",
      async (beforeSend) => { if (beforeSend()) sends++; },
    );
    if (scenario === "session") authRevision++;
    if (scenario === "navigation") onNavigation();
    pending(true);
    await operationDone;
    assert.equal(sends, scenario === "approval" ? 1 : 0);
  }
});

test("all EFHC user confirmations share one themed dialog and retain settings and cancellation guards", () => {
  const layout = source("components/Layout.tsx");
  const dialog = source("components/ui/ConfirmationDialog.tsx");
  const panels = source("pages/panels.tsx");
  const exchange = source("pages/exchange.tsx");
  const withdraw = source("pages/withdraw.tsx");
  const hook = source("hooks/useTestTelegramConfirmation.ts");
  for (const marker of ['if (kind === "watch_ad") return true;', 'if (!props.settings.confirm_actions) return true;', 'if (!gate) return true;', 'return await confirmOperation(title, detail, actionLabel)', '<ConfirmationDialog', 'colorThemeId={customization.colorThemeId}', 'subscribeAuthSessionInvalidation(cancel)', 'router.events.on("routeChangeStart", cancel)', 'pendingConfirmation.current = null']) assert.ok(layout.includes(marker), marker);
  assert.doesNotMatch(layout, /telegramConfirm\(/);
  for (const marker of ['surface="confirmation"', 'portalColorThemeId={props.colorThemeId}', 'onClose={() => props.onDecision(false)}', 'onClick={() => props.onDecision(true)}', 'data-modal-initial-focus']) assert.ok(dialog.includes(marker), marker);
  assert.ok(panels.includes('!customization.mutationBlocked && (canActivatePanel || Boolean(pendingPurchaseKey)),\n    true,'));
  assert.ok(panels.includes('t("panels.confirm_activate")'));
  assert.ok(exchange.includes('max: maxExchangeableKwh,\n  }, true)'));
  assert.ok(withdraw.includes('pendingRequests: items,\n  }, true)'));
  assert.ok(hook.includes('!guardAsyncConfirmation && !isTelegramConfirmationTest(isDemoBackendMode())'));
  assert.ok(withdraw.includes('const adConfirmed = await runRequiredWithdrawAd()'));
  assert.ok(source("pages/tasks.tsx").includes('AdManager.runRewardedAd'));
});

test("confirmation buttons share the cancellation button style", () => {
  const css = readFileSync(new URL("../../../frontend/public/react-runtime-layout.css", import.meta.url), "utf8");
  assert.ok(source("pages/_app.tsx").includes("/react-runtime-layout.css"));
  assert.doesNotMatch(source("styles/dialog-navigation.css"), /efhc-confirmation-actions/);
  const rule = css.match(/\.efhc-confirmation-actions button\s*\{([^}]+)\}/)?.[1];
  assert.ok(rule);
  assert.match(rule, /background:\s*var\(--tg-secondary-bg\)/);
  assert.match(rule, /color:\s*var\(--efhc-color-text, var\(--tg-text\)\)/);
  assert.doesNotMatch(css, /\.efhc-confirmation-actions button:(?:last-child|first-child|nth-child)/);
});

test("all supported languages localize the panel activation decision", () => {
  for (const lang of ["en","ru","uk","de","fr","es","it","tr","pl","da","hi","id","sw","pt","ko","ja"]) {
    const dict = JSON.parse(readFileSync(new URL("../../../frontend/public/locale/" + lang + ".json", import.meta.url), "utf8"));
    assert.ok(dict["panels.confirm_activate"] && dict["panels.confirm_activate"] !== "OK", lang);
    if (lang === "ru") assert.equal(dict["panels.confirm_activate"], "Активировать");
  }
});


test("a rejected live Telegram credential recovers once without replaying actions or relogging after logout", () => {
  const auth = source("auth/AuthSessionProvider.tsx");
  const invalidation = source("lib/auth-session.ts");
  const demo = source("demo/session.ts");
  const layout = source("components/Layout.tsx");
  const deposit = source("components/DepositModal.tsx");
  assert.match(invalidation, /listener\(reason\)/);
  assert.match(demo, /if \(!authorization \|\| getAuthAuthorizationHeader\(\) !== authorization\) return;/);
  assert.match(demo, /clearAuthSession\("server_rejected"\)/);
  const start = auth.indexOf('if (reason === "server_rejected"');
  const end = auth.indexOf("guestBootstrapStarted.current = false;", start);
  assert.ok(start >= 0 && end > start);
  const guard = auth.slice(start, end);
  for (const [reason, logout, flight, signed, expected] of [
    ["server_rejected", false, false, true, true],
    ["local", false, false, true, false],
    ["server_rejected", true, false, true, false],
    ["server_rejected", false, true, true, false],
    ["server_rejected", false, false, false, false],
  ]) {
    const pending = {current:false};
    runInNewContext(guard, {reason, explicitLogout:{current:logout},
      telegramLoginFlight:{current:flight}, getTelegramInitData:()=>signed,
      telegramRecoveryPending:pending});
    assert.equal(pending.current, expected);
  }
  assert.match(auth, /telegramRecoveryPending\.current = false;\s*void loginTelegram\(\)\.catch/);
  assert.match(auth, /explicitLogout\.current = true;\s*telegramRecoveryPending\.current = false;/);
  assert.match(layout, /authSession\.context\.global_id !== globalId \|\| !getAuthAuthorizationHeader\(\)/);
  assert.match(deposit, /authSession\.status === "authenticated" \? authSession\.context\?\.global_id/);
});
