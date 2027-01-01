import assert from "node:assert/strict";
import fs from "node:fs";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import test from "node:test";
import vm from "node:vm";

test("seven administrative ledger reasons use only the two neutral user labels", () => {
  const source = fs.readFileSync(new URL("../../../frontend/src/components/ProfileModal.tsx", import.meta.url), "utf8");
  const start = source.indexOf("  const reasonLabel = ");
  const end = source.indexOf("  const [avatarEditorOpen", start);
  assert.ok(start >= 0 && end > start);
  const label = vm.runInNewContext(compileTestSnippet(source.slice(start, end)) + ";reasonLabel", { t: key => key });
  for (const code of ["admin_manual_regular_credit", "admin_manual_bonus_credit", "admin_force_fulfill_shop_order"]) {
    assert.equal(label(code), "history.reason.efhc_credit");
  }
  for (const code of ["admin_manual_regular_debit", "admin_manual_bonus_debit", "panel_protective_reversal", "panel_reactivation"]) {
    assert.equal(label(code), "history.reason.efhc_debit");
  }
  assert.equal(label("panel_activation"), "profile.reason.panel_activation");
  assert.equal(label("other_reason"), "other_reason");
});

test("neutral EFHC labels have explicit translations in all supported dictionaries", () => {
  const root = new URL("../../../frontend/public/locale/", import.meta.url);
  const localeFiles = fs.readdirSync(root).filter(name => name.endsWith(".json"));
  for (const file of localeFiles) {
    const dict = JSON.parse(fs.readFileSync(new URL(file, root), "utf8"));
    for (const key of ["history.reason.efhc_credit", "history.reason.efhc_debit"]) {
      assert.ok(typeof dict[key] === "string" && dict[key].includes("EFHC"), file + " " + key);
    }
    assert.notEqual(dict["history.reason.efhc_credit"], dict["history.reason.efhc_debit"]);
  }
  const brazil = JSON.parse(fs.readFileSync(new URL("../../../frontend/src/lib/portuguese-brazil.json", import.meta.url), "utf8"));
  assert.equal(brazil["history.reason.efhc_credit"], "Crédito de EFHC");
  assert.equal(brazil["history.reason.efhc_debit"], "Débito de EFHC");
  const ru = JSON.parse(fs.readFileSync(new URL("ru.json", root), "utf8"));
  assert.equal(ru["history.reason.efhc_credit"], "Начисление EFHC");
  assert.equal(ru["history.reason.efhc_debit"], "Списание EFHC");
});


test("Shop coin credit has a distinct label, not the VIP NFT purchase label", () => {
  const source = fs.readFileSync(new URL("../../../frontend/src/lib/humanLabels.ts", import.meta.url), "utf8");
  const start = source.indexOf("export function balanceHistoryReasonLabel(");
  const end = source.indexOf("export function historySourceLabel(", start);
  assert.ok(start >= 0 && end > start);
  const code = source.slice(0, source.indexOf("export function taskStatusLabel(")) +
    source.slice(start, end).replace("export function", "function");
  const label = vm.runInNewContext(compileTestSnippet(code.replace("export type", "type")) + ";balanceHistoryReasonLabel");
  const ru = JSON.parse(fs.readFileSync(new URL("../../../frontend/public/locale/ru.json", import.meta.url), "utf8"));
  const t = key => ru[key] || key;
  assert.equal(label("shop_external_efhc_confirm", t), "Пакет EFHC");
  assert.equal(label("shop:EFHC_VIP_NFT_ANY", t), "EFHC VIP NFT");
  assert.equal(label("shop:EFHC_VIP_NFT_ANY_NUMBER_7351", t), "EFHC VIP NFT");
  assert.equal(label("deposit_direct_confirm", t), "Пополнение EFHC");
  const root = new URL("../../../frontend/public/locale/", import.meta.url);
  const locales = fs.readdirSync(root).filter(name => name.endsWith(".json")).map(name => new URL(name, root));
  locales.push(new URL("../../../frontend/src/lib/portuguese-brazil.json", import.meta.url));
  for (const url of locales) {
    const dict = JSON.parse(fs.readFileSync(url, "utf8"));
    assert.ok(dict["history.reason.shop_efhc_purchase"]?.includes("EFHC"), String(url));
    assert.notEqual(dict["history.reason.shop_efhc_purchase"], dict["history.reason.shop_purchase"]);
  }
  const modal = fs.readFileSync(new URL("../../../frontend/src/components/ProfileModal.tsx", import.meta.url), "utf8");
  const from = modal.indexOf("  const reasonLabel = ");
  const to = modal.indexOf("  const [avatarEditorOpen", from);
  const modalLabel = vm.runInNewContext(compileTestSnippet(modal.slice(from, to)) + ";reasonLabel", { t });
  assert.equal(modalLabel("shop_external_efhc_confirm"), "Пакет EFHC");
});
