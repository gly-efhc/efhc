import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { stripTypeScriptTypes } from "node:module";

const file = (name) => readFileSync(new URL(name, import.meta.url), "utf8");

test("profile navigation retains reference account surfaces without duplicate FAQ action", () => {
  const profile = file("../../../frontend/src/features/profile/WebProfilePage.tsx");
  assert.match(profile, /data-profile-content="profile"/);
  assert.match(profile, /data-profile-content="wallet"/);
  assert.match(profile, /data-profile-content="history"/);
  assert.match(profile, /className="source-stats two"/);
  assert.match(profile, /className="source-card source-profile-settings-card efhc-profile-action-card"/);
  assert.match(profile, /className="efhc-profile-topbar source-profile-topbar"/);
  assert.match(profile, /className="efhc-profile-hero source-profile-hero"/);
  assert.doesNotMatch(profile, /data-profile-faq-entry="button-1304"/);
  assert.doesNotMatch(profile, /efhc-profile-action-card--wallet-layout/);
  assert.doesNotMatch(profile, /efhc-history-card p-3/);
});

test("profile topbar and hero follow the reference mobile geometry for every color theme", () => {
  const profile = file("../../../frontend/src/features/profile/WebProfilePage.tsx");
  const css = file("../../../frontend/src/styles/globals.css");
  assert.match(profile, /className="source-button secondary" data-app-navigation="back"/);
  assert.match(profile, /className="efhc-profile-topbar_actions source-row"/);
  assert.match(profile, /className="efhc-profile-identity source-profile-identity"/);
  assert.match(profile, /className="source-stats two"/);
  assert.match(profile, /source-profile-compact-controls/);
  assert.match(css, /grid-template-columns: max-content minmax\(0, 1fr\) max-content !important/);
  assert.match(css, /#profilePage \.efhc-profile-hero\.source-profile-hero/);
  assert.match(css, /#profilePage \.source-stats \.source-stat/);
  assert.match(css, /rgba\(var\(--efhc-ct-accent-rgb\), \.30\)/);
});

test("three reference header controls keep their explicit source order on mobile", () => {
  const profile = file("../../../frontend/src/features/profile/WebProfilePage.tsx");
  const css = file("../../../frontend/src/styles/globals.css");
  assert.match(profile, /data-app-navigation="back"/);
  assert.match(profile, /className="efhc-profile-topbar_actions source-row"/);
  assert.match(css, /#profilePage \.source-profile-topbar > button\[data-app-navigation="back"\] \{\s*grid-column: 1 !important;/);
  assert.match(css, /#profilePage \.source-profile-topbar > strong \{\s*grid-column: 2 !important;/);
  assert.match(css, /#profilePage \.source-profile-topbar > \.efhc-profile-topbar_actions \{\s*grid-column: 3 !important;/);
  assert.match(css, /#profilePage \.source-profile-hero \.source-profile-identity \{\s*justify-items: stretch !important;/);
  assert.match(css, /#profilePage \.source-profile-hero \.source-profile-name \{\s*justify-self: start !important;/);
});

test("account identity action is at the bottom, guests never look verified, and four tabs remain", () => {
  const page = file("../../../frontend/src/features/profile/WebProfilePage.tsx");
  const providers = file("../../../frontend/src/features/profile/AccountProviders.tsx");
  assert.match(page, /data-profile-primary-navigation="profile-wallet-history-faq"/);
  assert.doesNotMatch(page, /label="Аккаунты"/);
  assert.match(page, /data-provider-entry="profile-footer"/);
  assert.match(page, /isDemoGuestSession\(\)/);
  assert.match(page, /data-provider-route="account-providers"/);
  assert.match(providers, /data-provider-auth-state=/);
  assert.match(providers, /data-provider-open-wallet="official-ton-connect"/);
});

test("gear retains four toggles and direct avatar editor preserves independent account services", () => {
  const page = file("../../../frontend/src/features/profile/WebProfilePage.tsx");
  const dialog = file("../../../frontend/src/components/profile/ProfileSettingsDialog.tsx");
  const shared = file("../../../frontend/src/components/ui/Modal.tsx");
  const layout = file("../../../frontend/src/components/Layout.tsx");
  const header = file("../../../frontend/src/components/GlobalHeader.tsx");
  const withdraw = file("../../../frontend/src/pages/withdraw.tsx");
  assert.match(page, /<ProfileSettingsDialog/);
  assert.match(page, /open=\{avatarEditorOpen\}/);
  assert.match(page, /setAvatarEditorOpen\(true\)/);
  assert.match(page, /<AvatarPreferenceEditor\s*\/>/);
  assert.match(page, /onClick=\{\(\) => setTab\("wallet"\)\}/);
  assert.match(page, /<ProfileWalletSection/);
  assert.match(page, /onConnect=\{ctx\.openWalletConnect\}/);
  assert.match(page, /onDisconnectSession=\{ctx\.disconnectWalletSession\}/);
  assert.match(page, /onMakePrimary=/);
  assert.match(page, /onRemove=/);
  assert.match(page, /onClick=\{\(\) => setTab\("history"\)\}/);
  assert.match(page, /<ProfileHistorySection/);
  assert.match(page, /onExportCsv=/);
  assert.match(page, /onExportXlsx=/);
  assert.match(page, /withdrawHref="\/withdraw"/);
  assert.match(page, /router\.push\("\/faq"\)/);
  assert.match(page, /router\.push\("\/admin"\)/);
  assert.match(header, /onClick=\{onDepositClick\}/);
  assert.match(header, /props\.onDeposit\(\)/);
  assert.match(layout, /onDeposit=\{\(\) => openDeposit\(\)\}/);
  assert.match(layout, /<DepositModal\s+open=\{depositOpen\}/);
  assert.match(withdraw, /useWithdrawalsPage\(\{ statusFilter: "all" \}\)/);
  assert.match(withdraw, /t\("withdraw.my_requests"\)/);
  assert.match(dialog, /<PwaMaintenanceSection\s*\/>/);
  assert.match(dialog, /data-profile-settings-compact="four"/);
  assert.match(dialog, /referenceLayout="settings"/);
  const settings = file("../../../frontend/src/lib/settings.ts");
  assert.match(settings, /music_enabled: true,/);
  assert.match(settings, /sfx_enabled: true,/);
  assert.match(settings, /haptics_enabled: true,/);
  assert.match(settings, /reduce_motion: false,/);
  for (const setting of ["reduce_motion", "sfx_enabled", "haptics_enabled", "music_enabled"]) {
    assert.ok(dialog.includes('key: "' + setting + '"'));
  }
  assert.match(shared, /data-modal-reference-layout=\{props\.referenceLayout\}/);
});

test("OWNER I09: one settings gear belongs to Interface card, not the hero", () => {
  const profile = file("../../../frontend/src/features/profile/WebProfilePage.tsx");
  const css = file("../../../frontend/src/styles/globals.css");
  const topbarStart = profile.indexOf('className="efhc-profile-topbar source-profile-topbar"');
  const heroStart = profile.indexOf('className="efhc-profile-hero source-profile-hero"', topbarStart);
  const tabsStart = profile.indexOf('data-profile-primary-navigation="profile-wallet-history-faq"', heroStart);
  const interfaceStart = profile.indexOf('className="source-card source-profile-settings-card efhc-profile-action-card"', tabsStart);
  assert.ok(topbarStart >= 0 && heroStart > topbarStart && tabsStart > heroStart && interfaceStart > tabsStart);
  const topbar = profile.slice(topbarStart, heroStart);
  const hero = profile.slice(heroStart, tabsStart);
  const interfaceCard = profile.slice(interfaceStart, profile.indexOf('className="source-profile-compact-controls"', interfaceStart));
  assert.match(topbar, /router\.push\("\/admin"\)/);
  assert.doesNotMatch(topbar, /data-profile-settings-entry=/);
  assert.doesNotMatch(hero, /data-profile-settings-entry=/);
  assert.doesNotMatch(hero, /efhc-profile-admin-marker/);
  assert.match(interfaceCard, /data-profile-settings-entry="interface-card" data-profile-settings-placement="interface-card"/);
  assert.match(interfaceCard, /onClick=\{\(\) => setSettingsOpen\(true\)\}/);
  assert.equal((profile.match(/data-profile-settings-entry=/g) || []).length, 1);
  assert.match(css, /#profilePage \.source-profile-settings-card \.efhc-profile-settings-button \{/);
  assert.doesNotMatch(css, /#profilePage \.source-profile-hero \.efhc-profile-settings-hero-entry/);
});

test("OWNER I08 screenshots: omit only Wallet and Balance teal-to-gold decoration", () => {
  const css = file("../../../frontend/src/styles/globals.css");
  const wallet = file("../../../frontend/src/components/profile/ProfileWalletSection.tsx");
  const history = file("../../../frontend/src/components/profile/ProfileHistorySection.tsx");
  assert.match(css, /#profilePage \[data-profile-content="wallet"\] \.efhc-wallet-trust-section::before/);
  assert.match(css, /#profilePage \[data-profile-content="history"\] \.efhc-history-trust-section::before \{[\s\S]*?content: none !important;[\s\S]*?display: none !important;/);
  assert.match(wallet, /data-public-surface="wallet"/);
  assert.match(wallet, /data-wallet-connection-feedback="safe"/);
  assert.match(wallet, /props\.connectionPhase === "error" \|\| props\.connectionPhase === "rejected"/);
  assert.match(history, /data-public-surface="history"/);
  assert.match(history, /data-history-balances="total-main-bonus"/);
  assert.doesNotMatch(css, /#profilePage\s+\.efhc-energy-progress-track\s*\{\s*display:\s*none/);
  assert.match(css, /#profilePage \.source-profile-third-row \.efhc-profile-status--level \{[\s\S]*?display: flex;[\s\S]*?white-space: nowrap;/);
});



test("provider and both compact dialogs use the same ten CT tokens", () => {
  const css = file("../../../frontend/src/styles/globals.css");
  const registry = file("../../../frontend/src/lib/colorThemeRegistry.ts");
  for (let index = 1; index <= 10; index++) {
    const theme = "CT-" + String(index).padStart(2, "0");
    assert.ok(registry.includes('id: "' + theme + '"'), theme);
    assert.ok(css.includes('.efhc-user-direct-deposit-portal[data-color-theme-id="' + theme + '"]'), theme);
  }
  assert.match(css, /efhc-profile-provider-page/);
  assert.match(css, /efhc-profile-provider-entry/);
  assert.match(css, /data-modal-reference-layout="settings"/);
  assert.match(css, /data-modal-reference-layout="deposit"/);
  assert.match(css, /var\(--efhc-ct-accent-rgb\)/);
});

test("wallet surface exposes one official connect action with verified bound addresses", () => {
  const wallet = file("../../../frontend/src/components/profile/ProfileWalletSection.tsx");
  const walletItem = file("../../../frontend/src/components/profile/wallet/WalletListItem.tsx");
  const address = file("../../../frontend/src/components/profile/wallet/WalletAddressVerification.tsx");
  assert.match(wallet, /standalone-wallet-layout/);
  assert.match(wallet, /standalone-wallet-list/);
  assert.match(wallet, /source-card-title efhc-wallet-section-heading/);
  assert.equal((wallet.match(/<Button/g) || []).length, 1);
  assert.match(wallet, /wallet\.is_active && wallet\.proof_verified === true/);
  assert.match(wallet, /wallet\.is_active && wallet\.is_project_test === true/);
  assert.match(wallet, /wallet\.proof_verified === true && sameTonAddress/);
  assert.doesNotMatch(walletItem, /data-wallet-project-test|>TEST</);
  assert.doesNotMatch(wallet, /WalletConnectBanner/);
  assert.match(walletItem, /standalone-wallet-actions/);
  assert.match(address, /standalone-wallet-address/);
  assert.match(address, /standalone-wallet-copy-feedback/);
});

test("balance sheet preserves three separate amounts and real unified history", () => {
  const history = file("../../../frontend/src/components/profile/ProfileHistorySection.tsx");
  for (const asset of ["EFHC", "EFHCm", "EFHCb"]) {
    assert.ok(history.includes('asset="' + asset + '"'));
  }
  for (const filter of ["all", "purchases", "exchange", "withdraw", "bonuses", "panels"]) {
    assert.ok(history.includes('"' + filter + '"'));
  }
  assert.match(history, /ProfileHistoryItem/);
  assert.match(history, /onExportCsv/);
  assert.match(history, /onExportXlsx/);
  assert.match(history, /data-history-online-page-size=\{50\}/);
});

test("deposit stays compact and external wallet owns transaction approval", () => {
  const deposit = file("../../../frontend/src/components/DepositModal.tsx");
  assert.match(deposit, /data-direct-deposit-summary="exchange-like"/);
  assert.doesNotMatch(deposit, /data-direct-deposit-review="ready"/);
  assert.match(deposit, /wallet\.proof_verified === true/);
  assert.match(deposit, /void sendTransaction\(ready\.tx\)\.then\(/);
  assert.doesNotMatch(deposit, /routePrimaryWalletExecution/);
});

test("profile and withdraw CSV/XLSX exports use the same server stream with distinct category scope", () => {
  const service = file("../../../frontend/src/services/profile.service.ts");
  const query = file("../../../frontend/src/queries/useProfile.ts");
  const profile = file("../../../frontend/src/features/profile/WebProfilePage.tsx");
  const withdraw = file("../../../frontend/src/pages/withdraw.tsx");
  const history = file("../../../frontend/src/components/profile/ProfileHistorySection.tsx");

  const downloadExport = service.slice(service.indexOf("export async function downloadProfileHistoryExport("));
  assert.match(downloadExport, /new URLSearchParams\(\{ category, format, delivery, pay: String\(pay\) \}\)/);
  assert.match(downloadExport, /response\.headers\.get\("content-type"\)/);
  assert.match(downloadExport, /profileExportGrantSchema\.safeParse/);
  assert.match(downloadExport, /if \(!parsed\.success\) throw/);
  assert.match(downloadExport, /getAuthSessionRevision\(\) === revision/);
  assert.match(downloadExport, /beforeSend: current/);
  assert.match(downloadExport, /export-ticket\?\$\{query\.toString\(\)\}`,\s*"POST"/);
  assert.match(downloadExport, /preparedDownloadUrl\(response\.url, "\/api\/profile\/history\/export-ticket",\s*grant\.ticket/);
  const coordinator = file("../../../frontend/src/lib/preparedFileDownload.ts");
  assert.match(coordinator, /url\.searchParams\.set\(ticketPath === "\/api\/admin\/logs\/export-ticket" \? "download_token" : "ticket", ticket\)/);
  assert.match(coordinator, /isTelegramMiniApp\(\) \? "telegram" : "browser"/);
  assert.match(coordinator, /return "telegram_sent"/);
  assert.doesNotMatch(coordinator, /webApp\.downloadFile/);
  assert.doesNotMatch(coordinator, /URL\.createObjectURL/);
  assert.doesNotMatch(downloadExport, /URL\.createObjectURL/);
  assert.match(query, /downloadProfileHistoryExport\(format, category, confirmPayment,\s*\(\) => \{ void refreshConfirmedAccountBalance\(queryClient, globalId, revision\)/);
  assert.match(downloadExport, /if \(pay && grant\.paid === true && current\(\)\)/);
  assert.match(profile, /mutateAsync\(\{ format, category: historyFilter \}\)/);
  assert.match(profile, /useState<HistoryFilter>\("all"\)/);
  assert.match(withdraw, /mutateAsync\(\{ format, category: "withdraw" \}\)/);
  assert.equal((withdraw.match(/data-history-export="(?:csv|xlsx)-server-side"/g) || []).length, 2);
  assert.doesNotMatch(withdraw, /useWalletBalanceHistory/);
  for (const category of ["all", "purchases", "exchange", "withdraw", "bonuses", "panels"]) {
    assert.ok(history.includes('"' + category + '"'), category);
    assert.ok(service.includes('"' + category + '"'), category);
  }
});

test("withdraw owner-approved form and page-entry contracts remain independent of export", () => {
  const withdraw = file("../../../frontend/src/pages/withdraw.tsx");
  const queries = file("../../../frontend/src/queries/useWithdrawals.ts");
  const modal = file("../../../frontend/src/components/ui/Modal.tsx");
  const layout = file("../../../frontend/src/components/Layout.tsx");
  const css = file("../../../frontend/src/styles/globals.css");
  assert.match(withdraw, /useWithdrawalsPage\(\{ statusFilter: "all" \}\)/);
  assert.match(withdraw, /\.filter\(\(item\) => item\.status !== "CANCELED" && \(statusFilter === "all" \|\| item\.status === statusFilter\)\)/);
  assert.doesNotMatch(withdraw, /refreshOnActivity|lastRefreshAtRef|withdrawalsRef/);
  assert.match(withdraw, /data-withdraw-action="load-more"/);
  assert.match(withdraw, /onClick=\{\(\) => void withdrawalsQ\.fetchNextPage\(\)\}/);
  assert.doesNotMatch(withdraw, /refreshWithdrawSurface/);
  assert.doesNotMatch(withdraw, /efhc-withdraw-primary-summary/);
  assert.match(withdraw, /!primaryWallet \? \(/);
  assert.match(withdraw, /data-amount-state=\{showAmountIssue/);
  assert.match(withdraw, /const showAmountIssue = amountIssue !== null && amountIssue !== "missing"/);
  assert.doesNotMatch(withdraw, /amountTouched|setAmountTouched/);
  assert.match(withdraw, /<FieldFeedback id="efhc-withdraw-amount-helper" hint=\{minHint\}/);
  assert.ok(withdraw.indexOf("<FieldFeedback") < withdraw.indexOf('data-withdraw-action="connect-wallet"'));
  assert.doesNotMatch(withdraw, /detail=\{t\("withdraw.min_hint"\)\}/);
  assert.doesNotMatch(withdraw, /surface="withdraw-ad"|AdManager|withdrawAdBusy/);
  assert.match(queries, /refetchType: "none"/);
  assert.match(queries, /reflectConfirmedRequest/);
  assert.doesNotMatch(queries, /staleTime: 10_000|refetchOnWindowFocus: "always"/);
  assert.match(modal, /data-modal-surface=\{props\.surface\}/);
  assert.match(layout, /efhc-user-toast-stack/);
  assert.match(layout, /isAdminRoute/);
  assert.match(css, /efhc-withdraw-create-card \[data-withdraw-action="create"\]/);
  assert.match(css, /efhc-modal-overlay\[data-modal-surface="withdraw-ad"\]/);
  assert.match(layout, /item.kind === "error" \? "alert" : "status"/);
  assert.match(css, /--efhc-toast-color:\s*var\(--efhc-ct-accent,/);
});

test("all ten CTs and only accepted XH/WD design bindings stay available", () => {
  const registry = file("../../../frontend/src/lib/interfaceVariantRegistry.ts");
  const css = file("../../../frontend/src/styles/globals.css");
  const baseTheme = file("../../../frontend/src/styles/user-interface-material.css");
  const wdThemes = file("../../../frontend/src/styles/faq-withdraw-themes.css");
  assert.match(registry, /XH: Object\.freeze\(\["XH-01", "XH-03", "XH-06", "XH-02", "XH-05"\]\)/);
  assert.match(registry, /WD: Object\.freeze\(\["WD-01","WD-24","WD-25"\]\)/);
  assert.match(registry, /XS: numbered\("XS", 1\)/);
  assert.match(registry, /XC: numbered\("XC", 1\)/);
  assert.match(registry, /XA: numbered\("XA", 1\)/);
  for (const design of ["XH-01", "XH-04", "XH-12"]) {
    assert.ok(css.includes('data-xh="' + design + '"'), design);
  }
  const material=file("../../../frontend/public/exchange-withdraw-material.css");
  assert.ok(material.includes('data-wd="WD-21"'));
  assert.doesNotMatch(material,/data-wd="WD-(?:02|06|10|13)"/);
  for (let n = 1; n <= 10; n++) {
    assert.ok(baseTheme.includes('data-color-theme-id="CT-' + String(n).padStart(2, "0") + '"'));
  }
});



test("wallet card actions precede address, align top right and retain primary/delete order", () => {
  const item = file("../../../frontend/src/components/profile/wallet/WalletListItem.tsx");
  const primary = file("../../../frontend/src/components/profile/wallet/WalletPrimaryCard.tsx");
  const css = file("../../../frontend/src/components/profile/wallet-cards.module.css");
  for (const card of [item, primary]) {
    assert.doesNotMatch(card, /data-wallet-project-test|>TEST</);
    assert.ok(card.indexOf("standalone-wallet-actions") < card.indexOf("<WalletAddressVerification"));
  }
  assert.ok(primary.indexOf('status="wallet-primary-badge"') < primary.indexOf('{props.onRemove ? ('));
  assert.match(css, /standalone-wallet-actions\)\s*\{[^}]*grid-row:\s*1;[^}]*justify-content:\s*flex-end;/s);
  assert.match(css, /efhc-wallet-address-zone\)\s*\{[^}]*grid-row:\s*2;/s);
});


test("wallet card shortens only the displayed address and copies the complete canonical TON address", () => {
  const address = file("../../../frontend/src/components/profile/wallet/WalletAddressVerification.tsx");
  const item = file("../../../frontend/src/components/profile/wallet/WalletListItem.tsx");
  const primary = file("../../../frontend/src/components/profile/wallet/WalletPrimaryCard.tsx");
  assert.match(address, /Address\.parse\(address\)/);
  assert.match(address, /Address\.parseFriendly\(address\)/);
  assert.match(address, /bounceable: false, urlSafe: true, testOnly: projectTest/);
  assert.match(address, /writeText\(publicAddress\)/);
  assert.match(address, /shortWalletAddress\(publicAddress\)/);
  assert.match(address, /data-wallet-copy-full-address="true"/);
  assert.match(address, /walletPresentation\(walletApp, walletRegistry\)/);
  assert.match(address, /disabled=\{!publicAddress\}/);
  assert.match(address, /return null;/);
  for (const card of [item, primary]) assert.match(card, /projectTest=\{wallet\.is_project_test === true\}/);
});


test("compact wallet identity resolves official names and shortens only visual addresses", async () => {
  const source = stripTypeScriptTypes(file("../../../frontend/src/lib/wallet-provider/walletPresentation.ts"));
  const { walletPresentation, shortWalletAddress } = await import(
    "data:text/javascript;base64," + Buffer.from(source).toString("base64")
  );
  const registry = [
    { adapterId: "tonconnect", appName: "mytonwallet", walletKey: "mytonwallet", name: "My Wallet", imageUrl: null },
    { adapterId: "other", appName: "tonkeeper", walletKey: "tonkeeper", name: "Not official", imageUrl: null },
  ];
  assert.equal(walletPresentation("mywallet", registry).name, "My Wallet");
  assert.equal(walletPresentation("tonkeeper", registry).name, "TON Connect");
  assert.equal(walletPresentation(null, registry).name, "TON Connect");
  const address = "UQ1234567890123456789012345678901234567890123abcd";
  assert.equal(shortWalletAddress(address), address.slice(0, 6) + "…" + address.slice(-6));
  assert.equal(shortWalletAddress("short"), "short");
});
