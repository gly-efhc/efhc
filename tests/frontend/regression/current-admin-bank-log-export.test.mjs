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
            assert.equal(options.body.global_id, "0000000042");
            if (cancelled) current = false;
            return { ok: true, url: responseOrigin + "/api/admin/logs/export-ticket",
              headers: { get: () => "application/json" },
              json: async () => ({ ticket: token, filename: "EFHC_bank_global_0000000042_2026-12-25.csv" }),
            };
          }};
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
