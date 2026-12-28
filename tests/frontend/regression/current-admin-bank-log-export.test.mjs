import assert from "node:assert/strict";
import test from "node:test";
import {readFileSync} from "node:fs";
import {createRequire} from "node:module";
import vm from "node:vm";
const require=createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("../../../frontend/package.json",import.meta.url));
const ts=require("typescript");
const read=p=>readFileSync(new URL("../../../frontend/src/"+p,import.meta.url),"utf8");
test("only exact GET log exports wait for file preparation; Bank reports export errors locally",()=>{
 const code=ts.transpileModule(read("demo/request.ts"),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText;
 const ctx={exports:{},URL};vm.runInNewContext(code,ctx);
 const timeout=ctx.exports.demoRequestTimeoutMs;
 assert.equal(timeout("https://api.example/api/admin/logs/export.csv?scope=bank&rows=100000","GET"),930000);
 assert.equal(timeout("https://api.example/api/admin/logs/export.xlsx?scope=bank&rows=all","GET"),930000);
 assert.equal(timeout("https://api.example/api/admin/logs/export.csv","POST"),15000);
 assert.equal(timeout("https://api.example/api/admin/reports/overview","GET"),15000);
 assert.equal(timeout("https://api.example/api/admin/logs/export.csv/other","GET"),15000);
 const bank=read("pages/admin/bank.tsx");
 const handler=bank.split("async function exportBankLogs")[1].split("useEffect")[0];
 assert.match(handler,/setExportError\(adminUiErrorMessage\(error, t\)\)/);
 assert.doesNotMatch(handler,/setMsg\(/);
 assert.match(handler,/exportInFlight\.current/);
 assert.match(bank,/Не удалось скачать журнал Банка/);
 const download=read("services/adminLogExport.service.ts");
});

test("native Admin download uses protected ticket, session checks and cancellation without Blob fallback", async () => {
  const transpile = path => ts.transpileModule(read(path), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText;
  let current = true, cancelled = false, anchorClicks = 0, calls = 0, callbackValue = false;
  let responseOrigin = "https://api.example";
  let nativeRequest;
  let expectedScope = "bank", expectedFormat = "csv", expectedGlobalId = "0000000042";
  let expectedFilename = "EFHC_bank_global_0000000042_2026-12-25.csv";
  const issuedKeys = new Set();
  const keyModule = { exports: {} };
  vm.runInNewContext(transpile("lib/idempotency.ts"), keyModule);
  const token = "A".repeat(43);
  const session = { expiresAt: Date.now() + 60_000 };
  const context = {
    exports: {}, URL, process: { env: {
      NEXT_PUBLIC_EFHC_DATA_SOURCE: "demo_backend",
      NEXT_PUBLIC_EFHC_BACKEND_API_ORIGIN: "https://api.example",
    }},
    window: { setTimeout, clearTimeout, location: { origin: "https://app.example" } },
    document: {
      createElement() { return { click() { anchorClicks++; }, remove() {} }; },
      body: { appendChild() {} },
    },
    require(path) {
      switch (path) {
        case "../data/transport":
          return { async transportRawRequest(url, method, options) {
            calls++;
            assert.equal(url, "/admin/logs/export-ticket");
            assert.equal(method, "POST");
            assert.equal(options.beforeSend(), true);
            assert.equal(options.body.global_id, expectedGlobalId);
            assert.equal(options.body.scope, expectedScope);
            assert.equal(options.body.format, expectedFormat);
            assert.match(options.idempotencyKey, /^[0-9a-f-]{36}$/i);
            assert.equal(issuedKeys.has(options.idempotencyKey), false);
            issuedKeys.add(options.idempotencyKey);
            if (expectedScope === "reports") {
              assert.equal(options.body.source, "bank");
              assert.equal(options.body.severity, "success");
              assert.equal(options.body.time, "day");
              assert.equal(options.body.rows, "all");
            }
            if (cancelled) current = false;
            return { ok: true, url: responseOrigin + "/api/admin/logs/export-ticket",
              headers: { get: () => "application/json" },
              json: async () => ({ ticket: token, filename: expectedFilename }),
            };
          }};
        case "../lib/idempotency": return keyModule.exports;
        case "../lib/preparedFileDownload": return coordinator.exports;
        case "../lib/adminViewState":
          return { captureAdminSession: () => session, isAdminSessionCurrent: () => current };
        case "../lib/telegram":
          return { getTelegramWebApp: () => ({
            initData: "test-fixture", isVersionAtLeast: () => true,
            downloadFile(request, cb) { nativeRequest = request; cb(callbackValue); },
          }) };
        default: throw new Error("Unexpected module " + path);
      }
    },
  };
  const coordinator = { ...context, exports: {}, require(path) {
    if (path === "./telegram") return {
      ...context.require("../lib/telegram"), isTelegramMiniApp: () => true,
    };
    if (path === "../demo/config") return { demoApiOrigin: () => "https://api.example" };
    throw new Error("Unexpected module " + path);
  }};
  vm.runInNewContext(transpile("lib/preparedFileDownload.ts"), coordinator);
  vm.runInNewContext(transpile("services/adminLogExport.service.ts"), context);
  const request = { scope: "bank", format: "csv", rows: "100", global_id: "0000000042" };
  const download = context.exports.downloadNativeAdminLog;
  assert.equal(await download(request), "cancelled");
  assert.equal(anchorClicks, 0);
  assert.equal(nativeRequest.url, "https://api.example/api/admin/logs/export-download?download_token=" + token);
  assert.equal(nativeRequest.file_name, "EFHC_bank_global_0000000042_2026-12-25.csv");
  callbackValue = true;
  assert.equal(await download(request), "requested");
  cancelled = true;
  nativeRequest = undefined;
  assert.equal(await download(request), "session_changed");
  assert.equal(nativeRequest, undefined);
  assert.equal(anchorClicks, 0);
  current = true;
  cancelled = false;
  responseOrigin = "https://untrusted.example";
  await assert.rejects(download(request), /admin_log_export_invalid_origin/);
  assert.equal(anchorClicks, 0);
  assert.equal(calls, 4);

  responseOrigin = "https://api.example";
  expectedScope = "reports";
  for (const format of ["json", "csv", "txt", "xlsx"]) {
    expectedFormat = format;
    expectedFilename = `efhc-admin-safe-logs-global-0000000042-2026-12-25.${format}`;
    assert.equal(await download({ scope: "reports", format, rows: "all", global_id: "0000000042", source: "bank", severity: "success", time: "day" }), "requested");
    assert.equal(nativeRequest.file_name, `efhc-admin-safe-logs-global-0000000042-2026-12-25.${format}`);
    assert.equal(nativeRequest.url, "https://api.example/api/admin/logs/export-download?download_token=" + token);
  }
  assert.equal(calls, 8);
  for (const scope of ["reports", "bonuses", "referrals", "user_orders"]) {
    await assert.rejects(download({ scope, format:"csv", rows:"all" }), /admin_log_export_invalid_global_id/);
  }
  assert.equal(calls, 8);
  // All remaining native scope contracts already use this protected ticket;
  // retain valid per-scope filenames and filters (no unsupported TXT).
  const scopeCases = [
    ["bank", "EFHC_bank_global_0000000042_", "0000000042", true],
    ["panels", "EFHC_panels_global_0000000042_", "0000000042", true],
    ["bonuses", "EFHC_bonus_0000000042_", "0000000042", false],
    ["referrals", "EFHC_referrals_0000000042_", "0000000042", true],
    ["withdrawals", "EFHC_withdrawals_global_0000000042_", "0000000042", true],
    ["orders", "efhc-shop-orders-", null, false],
    ["user_orders", "efhc-shop-orders-global-0000000042-", "0000000042", false],
    ["vip_issuance", "efhc-vip-nft-issuance-global-0000000042-", "0000000042", true],
    ["deposits", "efhc-direct-deposits-global-0000000042-", "0000000042", true],
    ["vip_map", "efhc-vip-number-map-", null, false],
  ];
  let scopeAttempts = 0;
  for (const [scope, prefix, globalId, txtAllowed] of scopeCases) {
    expectedScope = scope;
    expectedGlobalId = globalId;
    for (const format of txtAllowed ? ["json", "csv", "txt", "xlsx"] : ["json", "csv", "xlsx"]) {
      expectedFormat = format;
      expectedFilename = prefix + "2026-12-25." + format;
      assert.equal(await download({scope, format, rows:"all", global_id:globalId || undefined}), "requested");
      assert.equal(nativeRequest.file_name, expectedFilename);
      assert.equal(nativeRequest.url, "https://api.example/api/admin/logs/export-download?download_token=" + token);
      scopeAttempts++;
    }
  }
  assert.equal(scopeAttempts, 36);
  assert.equal(calls, 8 + scopeAttempts);
  assert.equal(issuedKeys.size, calls);
  assert.equal(anchorClicks, 0);
  const reports=read("pages/admin/reports.tsx"), shell=read("components/admin/AdminPage.tsx");
  assert.match(shell, /className="efhc-admin-shell grid gap-4"/);
  assert.match(reports, /data-admin-reports-global-search-scope="[^"]+"[\s\S]*?columnGap: "\.45rem", rowGap: "1rem"/);
  assert.match(read("components/admin/AdminLogsEventsDashboardRuntime.tsx"), /scope: "reports", format, rows: "all", global_id: scopedGlobalId,[\s\S]*?source, severity, time/);

  const rawContext = { exports: {}, fetch() { throw new Error("network must not be called"); },
    require(path) {
      if (path === "../lib/auth-session") return { getAuthAuthorizationHeader: () => "test-bearer" };
      if (path === "../lib/api") return {
        ApiError: class extends Error { constructor(options) { super(options.code); }},
        getApiBase: () => "", normalizeApiPath: p => p, performProductionHttpRequest() {},
      };
      if (path === "./transport") return { registerTransport() {} };
      throw new Error(path);
    }};
  vm.runInNewContext(transpile("data/productionTransport.ts"), rawContext);
  await assert.rejects(rawContext.exports.productionTransport.requestRaw("/admin/logs/export-ticket", "POST", {
    beforeSend: () => false,
  }), /CONFIRMED_OPERATION_CONTEXT_CHANGED/);
  const timeoutContext = { exports: {}, URL };
  vm.runInNewContext(transpile("demo/request.ts"), timeoutContext);
  assert.equal(timeoutContext.exports.demoRequestTimeoutMs("https://api.example/api/admin/logs/export-ticket", "POST"), 930000);
});
