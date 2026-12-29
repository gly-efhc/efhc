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
