import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
const read = path=>readFileSync(new URL("../../../frontend/src/"+path,import.meta.url),"utf8");
test("Only actual Task ad errors use the canonical themed modal above the customization dock",()=>{
 const page=read("pages/tasks.tsx"),modal=read("components/ui/Modal.tsx");
 const block=page.slice(page.indexOf("<Modal\n        open={adOpen}"));
 assert.match(block,/surface="task-ad"/);assert.match(block,/portalColorThemeId=\{customization\.colorThemeId\}/);
 assert.match(block,/role="status"/);
 assert.match(modal,/surface\?:[^;]*"task-ad"/);
 const css=read("styles/task-ad-dialog.css");
 assert.match(css,/z-index:\s*100/);assert.match(css,/95%,\s*var\(--efhc-ct-accent/);
 assert.match(css,/border:\s*1px solid/);assert.match(css,/box-shadow:\s*none/);
 assert.match(css,/font-weight:\s*400/);
 assert.match(read("pages/_app.tsx"),/import "\.\.\/styles\/task-ad-dialog\.css"/);
});
