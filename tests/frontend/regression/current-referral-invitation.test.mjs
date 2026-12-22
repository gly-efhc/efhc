import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { invitationPreviewUrl, invitationShareUrl, referralCodeFromLink } from "../../../frontend/src/features/referral-invite/share-plan.ts";
const read = path => readFileSync(new URL("../../../"+path,import.meta.url),"utf8");
test("approved 22 invitation editions are identical across native share and browser",()=>{
 const front=JSON.parse(read("frontend/src/features/referral-invite/invitation-copy.json"));
 const back=JSON.parse(read("backend/app/identity/referral_invitation_copy.json"));
 assert.deepEqual(front,back);
 assert.deepEqual(Object.keys(front).sort(),["ru","en","uk","de","fr","es","it","tr","pl","da","hi","id","sw","pt-PT","pt-BR","ko","ja","vi","ms","th","fil","nl"].sort());
 for(const [locale,c] of Object.entries(front))for(const key of ["body","invite","action","invalid"])assert.ok(c[key]?.trim(),locale+":"+key);
 assert.equal(front.ru.body,"Активируй энергетические панели, генерируй энергию, обменивай kWh на EFHC и развивай свою энергетическую империю.");
 assert.equal(front.ru.invite,"Присоединяйся к игре по моей персональной ссылке!");
 assert.equal(front.ru.action,"Начать игру");
});
test("the same referral code survives each social URL exactly once",()=>{
 const direct="https://t.me/ExampleInviteBot?start=ref_ABCD1234";
 assert.equal(referralCodeFromLink(direct),"ABCD1234");
 const preview=invitationPreviewUrl("https://example.test","/app","pt-BR",direct);
 const link=new URL(preview);
 assert.equal(link.pathname,"/app/invitation/pt-BR/index.html");
 assert.equal(link.searchParams.get("code"),"ABCD1234");
 assert.equal(link.searchParams.get("bot"),"ExampleInviteBot");
 assert.equal(new URL(invitationShareUrl("telegram",direct,"Text")).searchParams.get("url"),direct);
 assert.equal(new URL(invitationShareUrl("x",preview,"Text")).searchParams.get("url"),preview);
 assert.equal(new URL(invitationShareUrl("facebook",preview,"Text")).searchParams.get("u"),preview);
 assert.equal(new URL(invitationShareUrl("whatsapp",preview,"Text")).searchParams.get("text"),"Text\n\n"+preview);
 assert.equal(new URL(invitationShareUrl("viber",preview,"Text")).searchParams.get("text"),"Text\n\n"+preview);
 for(const unsafe of ["https://t.me.evil.test/ExampleInviteBot?start=ref_ABCD1234","https://test@t.me/ExampleInviteBot?start=ref_ABCD1234","https://t.me/ExampleInviteBot?start=ref_../malicious","http://t.me/ExampleInviteBot?start=ref_ABCD1234"])assert.equal(referralCodeFromLink(unsafe),null);
});
test("native share requires an explicit tap, never sends or changes owner data",()=>{
 const share=read("frontend/src/features/referral-invite/share.ts");
 const page=read("frontend/src/pages/referrals.tsx");
 const launch=read("frontend/public/invitation/launch.js");
 const generator=read("frontend/src/features/referral-invite/generate-invitation-pages.mjs");
 assert.match(share,/getAuthSessionRevision\(\) !== revision/);
 assert.match(share,/webApp\.shareMessage\(prepared\.message_id/);
 assert.match(share,/invitation\/telegram", "POST", \{ body: \{ locale \}/);
 assert.match(page,/await shareTelegramInvitation\(shareLocale, referralLink\)/);
 assert.doesNotMatch(page,/share_invite_text/);
 assert.match(launch,/params\.get\("bot"\)\?\.toLowerCase\(\) === bot\.toLowerCase\(\)/);
 assert.doesNotMatch(launch,/location\.href\s*=|location\.replace\(/);
 assert.match(generator,/og:image/);
 assert.match(generator,/summary_large_image/);
 assert.match(generator,/noindex,nofollow/);
 // No shared canonical og:url tag that can strip the unique referral address.
 assert.doesNotMatch(generator,/property="og:url"/);
});
