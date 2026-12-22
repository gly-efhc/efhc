import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
const read=p=>readFileSync(new URL("../../../"+p,import.meta.url),"utf8");
test("Admin shares the saved Header and palette without USER body attributes",()=>{
 const layout=read("frontend/src/components/Layout.tsx"),header=read("frontend/src/components/GlobalHeader.tsx"),provider=read("frontend/src/components/interface-settings/InterfaceCustomizationProvider.tsx");
 assert.match(header,/const headerThemeVariant = headerThemeSurface.selection/);
 assert.match(header,/data-admin-header-square=\{/);
 assert.match(layout,/data-color-theme-id=\{isAdminRoute \? undefined : customization.colorThemeId\}/);
 assert.match(provider,/getColorThemeDefinition\(colorThemeId\).accent/);
 assert.match(provider,/root.removeAttribute\("data-admin-active-color-theme-id"\)/);
});
test("Admin progress bar reference colors remain distinct from active palette",()=>{
 const css=read("frontend/src/styles/admin-active-palette.css");
 assert.match(css,/chart="reserve"\] > div > i \{background:#58c7b4;/);
 assert.match(css,/chart="circulation"\] > div > i \{background:#a78bfa;/);
 assert.match(css,/is-manual .*background:#f59e0b;/);
 assert.match(css,/--efhc-admin-canon-accent: var\(--efhc-admin-palette-accent\)/);
 assert.doesNotMatch(css,/\b(?:height|width|padding|margin|border-radius)\s*:/);
});
