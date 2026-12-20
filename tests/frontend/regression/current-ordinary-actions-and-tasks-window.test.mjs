import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
const read=p=>readFileSync(new URL("../../../frontend/src/"+p,import.meta.url),"utf8");
test("The Tasks summary and list share one frame without a nested scroll limit",()=>{
 const s=read("pages/tasks.tsx");
 assert.ok(/<GamePageShell[^>]*data-tasks-window="shared"[\s\S]*?<GameHero[\s\S]*?data-tasks-list-card-layout="compact"[\s\S]*?<\/GamePageShell>/.test(s));
 assert.ok(!s.includes("efhc-tasks-grid efhc-compact-list-limit"));
 assert.match(read("styles/ordinary-actions.css"), /\[data-tasks-window="shared"\]\s*\{[^}]*outline:\s*none/);
});
test("The referral link is one native read-only field with no automatic selection",()=>{
 const s=read("pages/referrals.tsx");
 assert.match(s,/<input[^>]*data-referral-link-presentation="full-scroll"[^>]*type="text"[^>]*readOnly[^>]*value=\{referralLink\}/);
 assert.doesNotMatch(s,/data-referral-link-(prefix|suffix)|onFocus=\{[^}]*\.select\(/);
 assert.ok(s.includes('await copyText(referralLink)'));
 assert.ok(s.includes('buildShareUrl(kind, referralLink, shareText)'));
 assert.match(s,/ctx\.toast\(t\("referrals\.link_copied"\), "success", "theme-border"\)/);
 assert.match(read("styles/globals.css"), /\.efhc-user-toast\[data-toast-frame="theme-border"\]\[data-toast-kind="success"\][^}]*border-color:\s*var\(--efhc-ct-accent\)/);
});
test("The visual canon is scoped to USER HUB and to the unselected Panels tab",()=>{
 const css=read("styles/ordinary-actions.css");
 assert.ok(css.includes('[data-action="HUB"][data-ordinary-header-action="true"] > span'));
 assert.ok(css.includes('[data-panels-tab-button][data-active="false"]'));
 assert.ok(!css.includes('[data-panels-tab-button][data-active="true"]'));
});

test("Tasks templates share the lower card finish without a separate hero tint",()=>{
 const css=read("styles/ordinary-actions.css");
 const rule=css.match(/:is\(\.efhc-game-hero, \.efhc-tasks-grid > \.efhc-task-card\[data-task-card="earning"\]\)\s*\{([^}]+)\}/);
 assert.ok(rule,"hero and actual lower cards must share a single material rule");
 assert.match(rule[1],/background:\s*var\(--efhc-chroma-card-background-color/);
 assert.match(rule[1],/border:\s*1px solid rgba\(var\(--efhc-ct-accent-rgb\)/);
 assert.match(rule[1],/border-radius:\s*var\(--tasks-card-radius\)/);
 assert.doesNotMatch(css,/\[data-tasks-window="shared"\] > \.efhc-game-hero \{/);
});
