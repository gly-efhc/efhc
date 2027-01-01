import { compileTestSource, runTestCommonJs } from "../helpers/test-compiler.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { dirname, relative, resolve, sep } from "node:path";
import vm from "node:vm";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../../../frontend");
const get = (name) => readFileSync(resolve(root, name), "utf8");
const pkg = JSON.parse(get("package.json"));
const lock = JSON.parse(get("package-lock.json"));
const cfg = JSON.parse(get("tsconfig.json"));

// OWNER minimum: later stable releases, including major versions, are eligible.
const minimumVersions = Object.freeze({
  "@tonconnect/sdk": "5.1.2",
  "@tonconnect/ui": "6.2.2",
  "@tonconnect/ui-react": "6.1.3",
});
function stableVersionAtLeast(version, minimum) {
  const parse = (value) => {
    if (typeof value !== "string" || !/^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/.test(value)) return null;
    return value.split(".").map(BigInt);
  };
  const actual = parse(version);
  const floor = parse(minimum);
  if (!actual || !floor) return false;
  for (let i = 0; i < 3; i++) {
    if (actual[i] !== floor[i]) return actual[i] > floor[i];
  }
  return true;
}

test("minimum version guard permits all newer stable releases, rejects downgrade and prerelease", () => {
  for (const [name, minimum] of Object.entries(minimumVersions)) {
    const [major, minor, patch] = minimum.split(".").map(Number);
    const version = (a,b,c) => [a,b,c].join(".");
    for (const candidate of [minimum, version(major,minor,patch + 1), version(major,minor + 1,0), version(major + 1,0,0), version(major,100,0)]) {
      assert.equal(stableVersionAtLeast(candidate, minimum), true, name + " " + candidate);
    }
    for (const candidate of [version(major - 1,99,99), version(major,minor,patch - 1), version(major + 1,0,0)+"-beta.1", "^" + minimum, "latest", "workspace:*"]) {
      assert.equal(stableVersionAtLeast(candidate, minimum), false, name + " " + candidate);
    }
  }
});

test("official UI is installed directly, not shadowed by a vendor alias", () => {
  for (const [name, minimum] of Object.entries(minimumVersions)) {
    const version = pkg.dependencies[name];
    assert.ok(stableVersionAtLeast(version, minimum), name + " must be a stable version >= " + minimum);
    assert.equal(lock.packages[""].dependencies[name], version);
    const entries = Object.entries(lock.packages).filter(([path]) => path.endsWith("node_modules/" + name));
    assert.equal(entries.length, 1, name + " must not have duplicate versions");
    assert.equal(entries[0][1].version, version);
    assert.equal(entries[0][1].resolved, "https://registry.npmjs.org/" + name + "/-/" + name.split("/")[1] + "-" + version + ".tgz");
    assert.match(entries[0][1].integrity, /^sha512-[A-Za-z0-9+/]+={0,2}$/);
    assert.equal(JSON.parse(get("node_modules/" + name + "/package.json")).version, version);
  }
  assert.equal(cfg.compilerOptions.paths?.["@tonconnect/ui-react"], undefined);
  assert.equal(
    existsSync(resolve(root, "src/lib/vendor/tonconnect-ui-react-compat.tsx")),
    false,
  );
});

test("installed npm graph has a single TonConnect SDK and no invalid or unsatisfied peers", () => {
  const run = (args) => spawnSync("npm", args, {
    cwd: root, encoding: "utf8", maxBuffer: 16 * 1024 * 1024, timeout: 30000,
  });
  const graph = run(["ls", "--all", "--json"]);
  assert.ifError(graph.error);
  let data;
  try { data = JSON.parse(graph.stdout); }
  catch { assert.fail("npm ls did not return a dependency graph: " + String(graph.stderr).slice(0, 1500)); }
  assert.equal(graph.status, 0, "npm dependency errors: " + JSON.stringify(data.problems ?? []).slice(0, 2000));
  // npm can report platform-specific optional entries as extraneous on this runner.
  // Keep them visible; reject every unknown extra and all invalid/missing/peer problems.
  const problems = data.problems ?? [];
  const compatibilityProblems = problems.filter(problem => {
    const extra = /^extraneous: (.+)@([^ ]+) (.+)$/.exec(problem);
    if (!extra || extra[1].startsWith("@tonconnect/")) return true;
    const lockPath = relative(root, extra[3]).split(sep).join("/");
    const entry = lock.packages[lockPath];
    return !entry || entry.optional !== true || entry.version !== extra[2];
  });
  assert.deepEqual(compatibilityProblems, [], "invalid/missing/peer dependencies or unexplained extras");
  const sdk = run(["ls", "@tonconnect/sdk", "--all", "--parseable"]);
  assert.ifError(sdk.error);
  assert.equal(sdk.status, 0, String(sdk.stderr).slice(0, 2000));
  const actualPaths = [...new Set(sdk.stdout.trim().split(/\r?\n/)
    .filter(path => /[\\/]node_modules[\\/]@tonconnect[\\/]sdk$/.test(path))
    .map(path => realpathSync(path)))];
  assert.equal(actualPaths.length, 1, "physically installed TonConnect SDK copies");
  const installed = {};
  for (const path of Object.keys(lock.packages).filter(path => /(?:^|\/)node_modules\/@tonconnect\/[^/]+$/.test(path))) {
    const actual = JSON.parse(get(path + "/package.json"));
    assert.equal(actual.version, lock.packages[path].version, actual.name);
    assert.ok(!installed[actual.name], "duplicate actual package: " + actual.name);
    installed[actual.name] = actual.version;
  }
  for (const name of ["react", "react-dom", "next"]) {
    installed[name] = JSON.parse(get("node_modules/" + name + "/package.json")).version;
    assert.equal(installed[name], lock.packages["node_modules/" + name].version, name);
  }
  console.log("EFHC_TONCONNECT_INSTALLED_GRAPH", JSON.stringify({ packages: installed, sdkCopies: actualPaths.length, npmProblems: problems, compatibilityProblems }));
});

test("one official client-only provider preserves EFHC protected shell during SSR", () => {
  const src = get("src/lib/wallet-provider/WalletProvider.tsx");
  assert.match(src, /import\("@tonconnect\/ui-react"\)/);
  assert.match(src, /ssr:\s*false/);
  assert.match(src, /DISCONNECTED_WALLET_CONTEXT/);
  assert.match(src, /OfficialTonConnectProvider/);
  assert.match(src, /tonConnectUI\.connectionRestored\.then/);
  assert.match(src, /canSettleTonConnectRestore/);
});

test("connect uses the official UI modal without the former custom chooser", () => {
  const layout = get("src/components/Layout.tsx");
  const adapter = get("src/lib/wallet-provider/adapters/TonConnectAdapter.ts");
  assert.equal(
    existsSync(resolve(root, "src/components/wallet/TonConnectWalletChooser.tsx")),
    false,
  );
  assert.doesNotMatch(layout, /TonConnectWalletChooser/);
  const browserShop = get("src/features/browser-shop/BrowserShopPage.tsx");
  assert.doesNotMatch(browserShop, /TonConnectWalletChooser/);
  assert.match(browserShop, /beginShopPaymentConnection:\s*beginPaymentConnection/);
  assert.match(browserShop, /await beginPaymentConnection\(\(\) => stillWalletScope\(scope\), scope\.proof\?\.ton_proof_payload/);
  const provider = get("src/lib/wallet-provider/WalletProvider.tsx");
  assert.match(provider, /const beginAdminPayoutConnection = useCallback[\s\S]*?setConnectRequestParameters\(null\)[\s\S]*?if \(!stillCurrent\(\)\) throw new Error\("AUTH_SESSION_REPLACED"\);[\s\S]*?await tonConnectUI\.openModal\(\)/);
  const primary = get("src/lib/wallet-provider/primaryWalletRouting.ts");
  assert.match(primary, /await args\.connectWallet\(\)/);
  assert.doesNotMatch(primary, /args\.connectWallet\(target\)/);
  assert.match(adapter, /await ui\.openModal\(\)/);
  assert.doesNotMatch(adapter, /ui\.connectWallet\(wallet\.walletKey\)/);
  assert.match(adapter, /ui\.setConnectionNetwork\(GENESIS_WALLET_CHAIN\)/);
});

test("additional verified wallet connection replaces only the active transport session", () => {
  const profile = get("src/components/profile/ProfileWalletSection.tsx");
  const layout = get("src/components/Layout.tsx");
  const webProfile = get("src/features/profile/WebProfilePage.tsx");
  assert.match(profile, /data-wallet-provider-action="connect"/);
  assert.doesNotMatch(profile, /WalletConnectBanner/);
  assert.match(profile, /wallet\.is_active && wallet\.proof_verified === true/);
  assert.match(profile, /wallet\.proof_verified === true && sameTonAddress/);
  assert.match(profile, /wallet\.is_active && wallet\.is_project_test === true/);
  assert.match(get("src/lib/wallet-provider/primaryWalletRouting.ts"), /wallet\.proof_verified !== false/);
  assert.equal((profile.match(/<Button/g) || []).length, 1, "reference wallet screen has one connect action");
  assert.match(layout, /const bindingMode = mode !== "execution_fallback";/);
  assert.match(layout, /if \(walletSession && bindingMode\) \{/);
  assert.match(profile, /onClick=\{\(\) => props\.onConnect\("binding"\)\}/);
  assert.match(profile, /props\.sessionConnected \? t\("portal\.browser_shop\.change_wallet"\)/);
  assert.match(layout, /if \(mode === undefined && restoreSettled && walletSession\) \{[\s\S]*?openProfile\("wallet"\);\s*return;/);
  assert.match(layout, /await disconnectWallet\(\)/);
  assert.match(layout, /setProofState\(null\)/);
  assert.match(layout, /const prepared = bindingMode\s*\? await prepareProof\(\)/);
  assert.doesNotMatch(profile, /<input[^>]*wallet.address/i);
});

test("real wallet Proof, chain and financial-send gates remain separate", () => {
  const adapter = get("src/lib/wallet-provider/adapters/TonConnectAdapter.ts");
  const proof = get("src/lib/tonconnect.ts");
  const testnet = get("src/lib/ton/testnet-guard.ts");
  assert.match(adapter, /bindVerifiedTonConnectWallet/);
  assert.match(proof, /checkTonProofEnvelope/);
  assert.match(proof, /requireGenesisWalletNetwork/);
  assert.match(proof, /requireGenesisTransactionNetwork/);
  assert.match(testnet, /TON_TESTNET_CHAIN\s*=\s*"-3"/);
  assert.match(proof, /TONCONNECT_TRANSACTION_RESPONSE_INVALID/);
});

test("TON Proof is prepared once on explicit connection, never rotated by session effects", () => {
  const src = get("src/components/Layout.tsx");
  assert.equal([...src.matchAll(/\bprepareProof\s*\(/g)].length, 1);
  assert.match(src, /const bindingMode = mode !== "execution_fallback";/);
  assert.match(src, /bindingMode\s*\? await prepareProof\(\)/);
  assert.match(src, /setProofState\(prepared\)/);
});

test("official TON hydration never replaces the already-mounted application tree", () => {
  const src = get("src/lib/wallet-provider/WalletProvider.tsx");
  assert.match(src, /<WalletProviderRuntime runtime=\{tonRuntime\}>/);
  assert.match(src, /\{props\.children\}\s*\{hydrated\s*\?\s*\(/);
  assert.match(src, /<OfficialTonConnectProvider[\s\S]*?<TonConnectRuntimeBridge/);
  assert.match(src, /function TonConnectRuntimeBridge\(/);
  assert.match(src, /function WalletProviderRuntime\(/);
  assert.match(src, /value=\{props\.runtime \? value : DISCONNECTED_WALLET_CONTEXT\}/);
  assert.doesNotMatch(src, /if \(!hydrated\)\s*\{[\s\S]*?return \(\s*<WalletProviderContext/);
});

test("EFHC owns Android Back and binding requires a matching server challenge", () => {
  const provider = get("src/lib/wallet-provider/WalletProvider.tsx");
  const layout = get("src/components/Layout.tsx");
  const proof = get("src/lib/tonconnect.ts");
  assert.match(provider, /enableAndroidBackHandler=\{false\}/);
  assert.match(layout, /if \(bindingMode && !prepared\) \{/);
  assert.match(layout, /const bindingMode = mode !== "execution_fallback";/);
  assert.match(layout, /setProofState\(prepared\)/);
  assert.match(proof, /String\(proof\.payload \?\? ""\) !== proofState\.ton_proof_payload/);
  assert.match(proof, /return await connectVerifiedTonWallet/);
});

test("public Pages manifest identifies its actual hosted app, not a different domain", () => {
  const manifest = JSON.parse(get("public/tonconnect-manifest.json"));
  const origin = "https://gly-efhc.github.io/efhc";
  assert.deepEqual(Object.keys(manifest).sort(), [
    "iconUrl", "name", "termsOfUseUrl", "url",
  ]);
  assert.equal(manifest.url, origin);
  assert.equal(manifest.iconUrl, origin + "/icon.png");
  assert.equal(manifest.termsOfUseUrl, "https://telegram.org/tos");
});

test("live challenge preflight rejects wrong domain, stale payloads and expiry", () => {
  // Run the actual TypeScript helper, not a duplicate JS interpretation.
  const source = get("src/lib/ton/ton-proof-challenge.ts");
  const js = compileTestSource(source, { target: "es2020" });
  const compiledExports = runTestCommonJs(js, {}, { timeout: 1000 });
  const preflight = compiledExports.assertFreshTonProofChallenge;
  assert.equal(typeof preflight, "function");

  const now = Date.parse("2026-11-12T00:00:00.000Z");
  const challenge = {
    ton_proof_payload: "server-issued-challenge",
    payload_token: "server-signed-token",
    domain: "gly-efhc.github.io",
    expires_at: new Date(now + 600_000).toISOString(),
  };
  assert.doesNotThrow(() => preflight(challenge, "gly-efhc.github.io", now));
  assert.doesNotThrow(() => preflight(challenge, "GLY-EFHC.GITHUB.IO.", now));
  assert.throws(() => preflight({ ...challenge, domain: "efhc.app" }, "gly-efhc.github.io", now), /TON_PROOF_DOMAIN_MISMATCH/);
  assert.throws(() => preflight(challenge, "efhc.app", now), /TON_PROOF_DOMAIN_MISMATCH/);
  assert.throws(() => preflight({ ...challenge, expires_at: "invalid-date" }, "gly-efhc.github.io", now), /TON_PROOF_CHALLENGE_EXPIRED/);
  assert.throws(() => preflight({ ...challenge, expires_at: new Date(now + 29_000).toISOString() }, "gly-efhc.github.io", now), /TON_PROOF_CHALLENGE_EXPIRED/);
  assert.throws(() => preflight({ ...challenge, payload_token: "" }, "gly-efhc.github.io", now), /TON_PROOF_CHALLENGE_INVALID/);
  assert.throws(() => preflight({ ...challenge, ton_proof_payload: "" }, "gly-efhc.github.io", now), /TON_PROOF_CHALLENGE_INVALID/);
  assert.match(get("src/lib/tonconnect.ts"), /assertFreshTonProofChallenge\(out, window\.location\.hostname\)/);
});

test("Browser Shop payment uses only the settled official TonConnect session, without forced binding or automatic primary selection", () => {
  const src = get("src/features/browser-shop/BrowserShopPage.tsx");
  assert.match(src, /const walletTransportReady = restoreSettled && !walletModalOpened/);
  assert.match(src, /walletSession\?\.adapterId === "tonconnect" \? walletSession\.address/);
  assert.match(src, /const paymentSessionReady = Boolean\(walletTransportReady && paymentWalletAddress\)/);
  const chooser = src.split("async function openWalletChooser")[1].split("async function performExternalPayment")[0];
  assert.match(chooser, /if \(!verifiedCheckoutOwner \|\| !token \|\| !selection \|\| checkoutFlight\.current \|\|\s*!walletTransportReady \|\| paymentFlight\.current \|\| pendingWalletScope\.current\) return;/);
  assert.match(chooser, /if \(!stillCurrent\(\)\) return;/);
  assert.match(chooser, /consumeShopWalletAddition\(\{ owner: scopedShopOwner, stillCurrent \}\);\s*if \(stillCurrent\(\)\) await openPaymentConnection\(selection, false, "", shopScopeRevision\)/);
  assert.match(chooser, /if \(!walletTransportReady \|\| !verifiedCheckoutOwner \|\| pendingWalletScope\.current \|\| paymentWalletAddress\) return;/);
  assert.match(chooser, /requestShopWalletProof\(scope\.token\)/);
  assert.doesNotMatch(chooser, /disconnectWallet/);
  assert.match(chooser, /await beginPaymentConnection\(\(\) => stillWalletScope\(scope\), scope\.proof\?\.ton_proof_payload/);
  assert.doesNotMatch(chooser, /prepareProof|selectBrowserShopPrimaryWallet|routePrimaryWalletExecution/);
  assert.match(src, /deferWalletAction\(checkout, desiredAddress\)/);
  assert.match(src, /pending\.token !== token \|\| pending\.owner !== scopedShopOwner \|\| pending\.tab !== activeTab/);
  assert.match(src, /pending\.selection && pending\.selection !== checkout/);
  assert.match(src, /if \(walletTransportReady && verifiedCheckoutOwner\) \{[\s\S]*?void payCheckout\(pending\.desiredAddress\);/);
  assert.match(src, /if \(paymentSessionReady\) \{[\s\S]*?performExternalPayment\(selection, paymentWalletAddress, deliveryWalletAddress\)/);
  assert.match(src, /payer_wallet: expectedAddress/);
  assert.match(src, /delivery_wallet: vip \? expectedDeliveryWallet : null/);
  assert.match(src, /sameTonAddress\(parsed\.delivery_wallet, expectedDeliveryWallet\)/);
  assert.match(src, /sameTonAddress\(parsed\.payer_wallet, expectedAddress\)/);
  assert.match(src, /sendTransaction\(\{ \.\.\.tx, from: expectedAddress, network: "-239" \}\)/);
  assert.match(src, /requireGenesisWalletNetwork\(latestPrepaymentPayer\.current\.walletChain\)/);
  assert.match(src, /publicRuntimeValue\("NEXT_PUBLIC_TON_RPC_ENDPOINT"\)\s*\|\|\s*GENESIS_JSON_RPC_ENDPOINT/);
  assert.match(src, /requireGenesisJsonRpcEndpoint\(usdtEndpoint\)/);
  assert.doesNotMatch(src, /isGenesisTestRuntime\(/);
  const networkPolicy = get("src/lib/ton/testnet-guard.ts");
  assert.match(networkPolicy, /export const TON_TESTNET_JSON_RPC_ENDPOINT/);
  assert.match(networkPolicy, /endpoint !== expected/);
  assert.match(networkPolicy, /export const GENESIS_JSON_RPC_ENDPOINT/);
  assert.match(networkPolicy, /TON_MAINNET_JSON_RPC_ENDPOINT/);
});

test("Telegram return routing is configured before the one official provider, with no legacy bot fallback", () => {
  const src = get("src/pages/_app.tsx");
  const provider = get("src/lib/wallet-provider/WalletProvider.tsx");
  const adapter = get("src/lib/wallet-provider/adapters/TonConnectAdapter.ts");
  const script = readFileSync(resolve(root, "../deployment/pages-tools/prepare_pages.py"), "utf8");
  const workflow = readFileSync(resolve(root, "../.github/workflows/efhc-pages.yml"), "utf8");
  assert.doesNotMatch(src, /https:\/\/t\.me\/efhc_bot\/app/);
  assert.match(src, /resolveTonConnectReturnUrl\(publicRuntimeValue\("NEXT_PUBLIC_TWA_RETURN_URL"\)\)/);
  assert.match(script, /os\.environ\.get\('NEXT_PUBLIC_TWA_RETURN_URL'/);
  assert.match(workflow, /vars\.NEXT_PUBLIC_TWA_RETURN_URL/);
  assert.match(provider, /returnStrategy: "back"/);
  assert.match(provider, /tonConnectUI\.connectionRestored\.then/);
  assert.doesNotMatch(provider, /\.restoreConnection\(/);
  assert.match(adapter, /args\.wallet\?\.account\?\.address \|\| ""/);
  assert.doesNotMatch(adapter, /args\.address \|\|/);
  const compiled = compileTestSource(get("src/services/appShell.service.ts"));
  const mod = { exports: {} };
  new Function("exports", "module", compiled)(mod.exports, mod);
  const link = mod.exports.resolveTonConnectReturnUrl;
  for (const value of ["https://t.me/example_bot/app?startapp=abc", "https://t.me/example_bot?startapp", "https://t.me/example_bot?startapp=command", "https://t.me/example_bot?startapp=command&mode=compact", "https://t.me/example_bot?mode=fullscreen&startapp"]) assert.equal(link(value), value);
  for (const value of [undefined, "", "https://other.example/bot/app", "http://t.me/example_bot/app", "https://t.me/", "https://name@t.me/app", "https://t.me/app#fragment", "https://t.me/example_bot", "https://t.me/example_bot/x", "https://t.me/example_bot/app/other", "https://t.me/example_bot/app%2fother", "https://t.me/example_bot/../example_bot/app", "https://t.me:443/example_bot/app", "https://t.me/example_bot?start=ref", "https://t.me/example_bot?mode=compact", "https://t.me/example_bot?startapp&start=ref", "https://t.me/example_bot?startapp&startapp=abc"]) assert.equal(link(value), undefined);
});

test("official lifecycle observes all applicable signals and closes only explicit connection cancellations",()=>{
 const provider=get("src/lib/wallet-provider/WalletProvider.tsx");
 const lifecycle=get("src/lib/wallet-provider/tonConnectLifecycle.ts");
 const layout=get("src/components/Layout.tsx");
 const shop=get("src/features/browser-shop/BrowserShopPage.tsx");
 for (const name of ["connection-completed","connection-error","connection-restoring-completed","connection-restoring-error","transaction-sent-for-signature","transaction-signed","transaction-signing-failed","sign-data-request-completed","sign-data-request-failed"]) assert.ok(lifecycle.includes(name));
 assert.match(provider,/onStatusChange\(\(\) =>/);
 assert.match(provider,/state\?\.status === "closed" && state\.closeReason === "action-cancelled"/);
 assert.match(layout,/subscribeTonConnectConnectionEnd[\s\S]*?setAccountLogin\(null\)/);
 assert.match(shop,/function clearWalletScope\(scope: PendingWalletScope\) \{[\s\S]*?if \(pendingWalletScope\.current !== scope\) return false;[\s\S]*?pendingWalletScope\.current = null;[\s\S]*?setPendingWalletConnection\(false\)/);
 assert.match(shop,/subscribeTonConnectConnectionEnd\(\(end, connectedAddress\) => \{[\s\S]*?if \(!scope \|\| !sameWalletScope\(scope\)\) return;[\s\S]*?if \(end === "cancelled" && address &&[\s\S]*?return;[\s\S]*?if \(!clearWalletScope\(scope\)\) return;[\s\S]*?setCheckout\(scope\.selection\)/);
 assert.match(provider,/tonConnectUI\.signData\(payload\)/);
 assert.match(provider,/tonConnectUI\.signMessage\(payload\)/);
 assert.doesNotMatch(lifecycle,/event\.detail|console\.|fetch\(/);
 assert.match(get("src/components/DepositModal.tsx"),/String\(latestOwner\.current \|\| ""\) !== ready\.ownerGlobalId/);
 assert.match(get("src/components/DepositModal.tsx"),/recordTonConnectReceipt\(ready\.ownerGlobalId, "deposit", result\)/);
 assert.match(shop,/recordTonConnectReceipt\(scopedShopOwner, "shop", walletResult\)/);
 assert.match(get("src/lib/wallet-provider/tonConnectReceipt.ts"),/forceRef: true/);
});

