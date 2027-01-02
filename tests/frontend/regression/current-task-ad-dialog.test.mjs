import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
const read = path=>readFileSync(new URL("../../../frontend/src/"+path,import.meta.url),"utf8");
test("Actual Task ad errors use one compact timed USER notice, not a confirmation",()=>{
 const page=read("pages/tasks.tsx"),modal=read("components/ui/Modal.tsx");
 const block=page.slice(page.indexOf("<Modal\n        open={adOpen}"));
 assert.match(block,/surface="task-ad"/);assert.match(block,/portalColorThemeId=\{customization\.colorThemeId\}/);
 assert.match(block,/shortNotice/);assert.match(block,/role="alert"/);
 assert.doesNotMatch(block,/<Button|data-ad-countdown/);
 assert.match(modal,/surface\?:[^;]*"task-ad"/);
 assert.match(modal,/data-modal-presentation=\{props\.shortNotice \? "short-notice" : undefined\}/);
 assert.match(modal,/props\.shortNotice \? null : \(/);
 assert.match(modal,/overlayRef\.current/);
 const css=read("styles/task-ad-dialog.css");
 assert.match(css,/align-items:\s*center\s*!important/);assert.match(read("styles/dialog-navigation.css"),/z-index:\s*2147483100\s*!important/);assert.match(css,/95%,\s*var\(--efhc-ct-accent/);
 assert.match(css,/border:\s*1px solid[^;]*\.24/);assert.match(css,/box-shadow:\s*none/);
 assert.match(css,/font-weight:\s*400/);
 assert.match(read("pages/_app.tsx"),/import "\.\.\/styles\/task-ad-dialog\.css"/);
});
test("3-second notice timer auto-closes only opt-in, clears on cancellation, and never restarts on unrelated render",()=>{
 const modal=read("components/ui/Modal.tsx");
 const marked=modal.match(/\/\* Short informational notices:[^]*?React\.useEffect\(\(\) => \{([^]*?)\n  \}, \[props\.open, props\.shortNotice, props\.closeDisabled, props\.onClose\]\);/);
 assert.ok(marked,"share one isolated short notice timeout effect");
 const effect=new Function("props","window",marked[1]);
 let timer=null,closed=0;
 const clock={setTimeout(fn,ms){assert.equal(ms,3000);timer=fn;return 8;},clearTimeout(id){assert.equal(id,8);timer=null;}};
 const base={open:true,shortNotice:true,closeDisabled:false,onClose:()=>closed++};
 for(const props of [{...base,open:false},{...base,shortNotice:false},{...base,closeDisabled:true}]){
   assert.equal(effect(props,clock),undefined);assert.equal(timer,null);
 }
 let dispose=effect(base,clock);assert.equal(closed,0);
 dispose();assert.equal(timer,null);assert.equal(closed,0);
 dispose=effect(base,clock);timer();assert.equal(closed,1);dispose();
 assert.match(read("pages/tasks.tsx"),/const closeAdResult = React\.useCallback\(/);
});
test("short notice dismissal consumes the click while ordinary modal sheet remains non-dismissive",()=>{
 const modal=read("components/ui/Modal.tsx");
 const overlay=modal.match(/onClick=\{\(event\) => \{\n([\s\S]*?if \(!props\.closeDisabled\) props\.onClose\(\);)\n      \}\}/);
 const sheet=modal.match(/onClick=\{\(event\) => \{ (if \(!props\.shortNotice\) event\.stopPropagation\(\);) \}\}/);
 assert.ok(overlay&&sheet,"actual modal click handlers");
 const dismiss=new Function("props","event",overlay[1]),inside=new Function("props","event",sheet[1]);
 let closed=0,stops=0,prevents=0;
 const event={stopPropagation(){stops++;},preventDefault(){prevents++;}};
 const props={shortNotice:true,closeDisabled:false,onClose:()=>closed++};
 inside(props,event);assert.deepEqual([closed,stops,prevents],[0,0,0]);
 dismiss(props,event);assert.deepEqual([closed,stops,prevents],[1,1,1]);
 dismiss({...props,closeDisabled:true},event);assert.deepEqual([closed,stops,prevents],[1,2,2]);
 inside({...props,shortNotice:false},event);assert.deepEqual([closed,stops,prevents],[1,3,2]);
 assert.match(modal,/if \(officialWalletOwnsInteraction\(document\)\) return/);
});
