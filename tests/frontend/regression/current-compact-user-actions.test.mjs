import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";

const root = new URL("../../../frontend/", import.meta.url);
const read = path => readFileSync(new URL(path, root), "utf8");

test("User export and appearance controls have full names in every locale", () => {
  const files = readdirSync(new URL("public/locale/", root)).filter(f => f.endsWith(".json"));
  assert.equal(files.length, 20);
  for (const file of files) {
    const dict = JSON.parse(read("public/locale/" + file));
    for (const key of ["appearance.customize", "appearance.save", "appearance.switch_theme"]) {
      assert.ok(dict[key]?.trim(), file + " " + key);
    }
    for (const format of ["CSV", "XLSX"]) {
      const name = dict["history.export_" + format.toLowerCase()];
      assert.ok(name.includes(format) && name.trim() !== format, file + " " + format);
    }
  }
});

test("Both export surfaces keep the file format visible and the full action accessible", () => {
  for (const path of ["src/components/profile/ProfileHistorySection.tsx", "src/pages/withdraw.tsx"]) {
    const source = read(path);
    for (const format of ["CSV", "XLSX"]) {
      const key = format.toLowerCase();
      const button = source.split('data-history-export="' + key + '-server-side"')[1]?.split("</Button>")[0];
      assert.ok(button?.includes('aria-label={t("history.export_' + key + '")}'), path);
      assert.ok(button.includes('<DownloadLabel format="' + format + '"'), path);
    }
    assert.match(source, /role="status".*history\.exporting/);
  }
  assert.match(read("src/components/ui/DownloadLabel.tsx"), /<svg aria-hidden="true"/);
});
