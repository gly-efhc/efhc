import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import test from "node:test";

const read = path => readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");
const routeManifest = JSON.parse(readFileSync(new URL("../../../ROUTES.json", import.meta.url), "utf8"));

test("OWNER Admin menu retains sixteen entries and replaces only panels/referrals slots", () => {
  const main = read("pages/admin/index.tsx");
  const modules = main.slice(main.indexOf("const ADMIN_MODULES"), main.indexOf("function bankPercentWidth"));
  const items = Array.from(modules.matchAll(/\{ href: "([^"]+)", label: "([^"]+)", category: "([^"]+)" \}/g), row => row.slice(1));
  assert.equal(items.length, 16);
  assert.deepEqual(items.slice(8, 10), [
    ["/admin/panels-referrals", "Панели и Рефералы", "engagement"],
    ["/admin/backup", "Бэкап", "system"],
  ]);
  assert.equal(items.some(([href]) => href === "/admin/panels" || href === "/admin/referrals"), false);
});

test("combined landing uses two independent vertical Admin links and no data operation", () => {
  const landing = read("pages/admin/panels-referrals.tsx");
  assert.match(landing, /<AdminPage[\s\S]*title="Панели и Рефералы"[\s\S]*backHref="\/admin"[\s\S]*refreshBankSnapshot=\{false\}/);
  assert.match(landing, /<div className="grid gap-3" data-admin-panels-referrals-navigation/);
  assert.match(landing, /<Button href="\/admin\/panels" variant="secondary" className="w-full"[\s\S]*>Панели<\/Button>[\s\S]*<Button href="\/admin\/referrals" variant="secondary" className="w-full"[\s\S]*>Рефералы<\/Button>/);
  assert.doesNotMatch(landing, /role="tab|useState|useEffect|useAdminLinkedTransport|apiRequest|fetch\(/);
  for (const page of ["panels.tsx", "referrals.tsx"]) {
    assert.match(read("pages/admin/" + page), /backHref="\/admin\/panels-referrals"/);
  }
});

test("new Admin routes have protected files and markers without removing existing routes", () => {
  const source = read("pages/_app.tsx");
  assert.match(source, /router\.pathname\.startsWith\("\/admin\/"\)/);
  assert.match(source, /const adminRouteBlocked = isAdminRoute/);
  for (const route of ["/admin/panels", "/admin/referrals", "/admin/panels-referrals", "/admin/backup"]) {
    assert.ok(routeManifest.pages.includes(route));
    assert.ok(existsSync(new URL("../../../frontend/src/pages" + route + ".tsx", import.meta.url)), route);
  }
  const markers = read("lib/adminThemePageRegistry.ts");
  assert.match(markers, /"\/admin\/panels": "ADM-09"/);
  assert.match(markers, /"\/admin\/referrals": "ADM-08"/);
  assert.match(markers, /"\/admin\/panels-referrals": "ADM-18"/);
  assert.match(markers, /"\/admin\/backup": "ADM-19"/);
  // No read-only proof mapping is provided for the privileged backup surface.
  const visual = read("proof/AdminVisualProofRouter.tsx");
  assert.match(visual, /"\/admin\/panels-referrals": proofPage/);
  assert.doesNotMatch(visual, /"\/admin\/backup": proofPage/);
});
