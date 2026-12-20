import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
const read=p=>readFileSync(new URL("../../../frontend/src/"+p,import.meta.url),"utf8");
test("The Tasks summary and list share one frame without a nested scroll limit",()=>{
 const s=read("pages/tasks.tsx");
 assert.ok(/<GamePageShell[^>]*data-tasks-window="shared"[\s\S]*?<GameHero[\s\S]*?data-tasks-list-card-layout="compact"[\s\S]*?<\/GamePageShell>/.test(s));
 assert.ok(!s.includes("efhc-tasks-grid efhc-compact-list-limit"));
});
test("The referral visual abbreviation never replaces the full copy/share address",()=>{
 const s=read("pages/referrals.tsx");
 assert.ok(s.includes('data-referral-link-presentation={referralLink ? "one-line" : undefined}'));
 assert.ok(s.includes('await copyText(referralLink)'));
 assert.ok(s.includes('buildShareUrl(kind, referralLink, shareText)'));
 assert.ok(s.includes('referralLink.slice(0, -8)') && s.includes('referralLink.slice(-8)'));
});
test("The visual canon is scoped to USER HUB and to the unselected Panels tab",()=>{
 const css=read("styles/ordinary-actions.css");
 assert.ok(css.includes('[data-action="HUB"][data-ordinary-header-action="true"] > span'));
 assert.ok(css.includes('[data-panels-tab-button][data-active="false"]'));
 assert.ok(!css.includes('[data-panels-tab-button][data-active="true"]'));
});
