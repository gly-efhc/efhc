import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const src = (path) => readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");

test("Portuguese entries are selectable and their explicit choice precedes country fallback", () => {
  const picker = src("components/profile/CompactLanguagePicker.tsx");
  assert.match(picker, /lang === "pt" \? \["pt-PT", "pt-BR"\]/);
  assert.match(picker, /Português \(Portugal\)/);
  assert.match(picker, /Português \(Brasil\)/);
  assert.match(src("pages/_app.tsx"), /settings\.portuguese_locale \?\? shopVariant \?\? countryPortugueseLocale/);
  assert.match(src("lib/settings.ts"), /portuguese_locale: parsePortugueseShopLocale\(source\.portuguese_locale\)/);
});
