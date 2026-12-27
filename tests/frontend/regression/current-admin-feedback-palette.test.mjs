import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
const read=p=>readFileSync(new URL("../../../"+p,import.meta.url),"utf8");

test("Admin feedback, inactive user badges and every checkbox use the active ten-theme palette",()=>{
 const css=read("frontend/src/styles/admin-active-palette.css");
 assert.match(css,/--efhc-admin-canon-accent: var\(--efhc-admin-palette-accent\)/);
 const block=css.split("/* OWNER visual acceptance:")[1];
 assert.ok(block);
 for(const name of [".efhc-user-empty-block",".efhc-user-info-block",".efhc-admin-ui-error",".efhc-admin-task-toast","[data-admin-feedback]",".efhc-profile-status--off","[data-admin-recent-global-id]","[data-admin-selected-avatar]","input[type=\"checkbox\"]:checked::before","input[type=\"checkbox\"]:indeterminate::before","input[type=\"checkbox\"]:disabled","input[type=\"checkbox\"]:focus-visible"]) assert.ok(block.includes(name),name);
 assert.match(block,/\[data-admin-module-root="true"\]/);
 assert.match(block,/\.efhc-modal-overlay:has\(/);
 assert.match(block,/border:1px solid var\(--efhc-admin-canon-border\) !important/);
 assert.doesNotMatch(block,/border:1px solid var\(--efhc-admin-canon-accent\) !important/);
 for(const selector of [".efhc-user-empty-block",".efhc-admin-task-minimal-empty",".efhc-safe-error-inline","[data-admin-layout-toast]"]) {
   assert.ok(block.includes(selector),selector);
 }
 assert.match(block,/box-shadow:none !important/);
 assert.match(block,/filter:none !important/);
 assert.match(block,/color:#fff !important/);
 assert.match(block,/font-weight:400 !important/);
 assert.match(block,/accent-color:var\(--efhc-admin-canon-accent\)/);
 assert.match(block,/background:currentColor/);
 assert.doesNotMatch(block,/\[role="(?:status|alert)"\]/);
 const feedbackGeometry = read("frontend/src/styles/admin-primitives.css").match(/\[data-admin-feedback\]:not\(\[data-admin-feedback="notice"\]\.fixed\)\s*\{([^}]+)\}/)?.[1];
 assert.ok(feedbackGeometry, "ordinary Admin feedback geometry exists");
 assert.match(feedbackGeometry, /border-radius:\s*var\(--efhc-admin-ui-control-radius,\s*12px\)/);

 const users=read("frontend/src/pages/admin/users.tsx");
 assert.match(users,/data-admin-feedback="notice"/);
 assert.match(users,/data-admin-selected-avatar=\{selected\.global_id\}/);
 assert.match(users,/key=\{selected\.global_id\} value=\{resolveDisplayAvatar\(selected\.avatar\)\}/);
 assert.match(users,/if \(data\.global_id !== requestedId\) throw/);
});
