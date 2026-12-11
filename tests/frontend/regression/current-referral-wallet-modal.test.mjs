import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
const read = (p) => readFileSync(new URL("../../../frontend/" + p, import.meta.url), "utf8");
test("referral list retains pagination and error retry, not redundant end or normal refresh",()=>{
  for(const p of ["ReferralRoster.tsx","ReferralListPage.tsx"]){
    const source=read("src/components/referrals/"+p);
    assert.doesNotMatch(source,/common\.end/);
    assert.equal([...source.matchAll(/actionLabel=\{[^}]*t\("common\.refresh"\)[^}]*\}/gs)].length,1);
    assert.doesNotMatch(source,/>\s*\{t\("common\.refresh"\)\}\s*<\/Button>/);
    assert.match(source,/!listQ\.isFetching && !listQ\.isError/);
    assert.match(source,/listQ\.hasNextPage && !listQ\.isError/);
    assert.match(source,/fetchNextPage/);
    assert.match(source,/intent="error"/);
  }
  assert.match(read("src/pages/referrals/my.tsx"), /<ReferralRoster tab=\{tab\}/);
});
test("wallet selection uses a compact mobile panel without altering signing dialogs",()=>{
  const css=read("src/styles/tonconnect-modal.css");
  assert.match(read("src/pages/_app.tsx"), /import "\.\.\/styles\/tonconnect-modal\.css"/);
  assert.match(css,/data-tc-wallets-modal-container/);
  assert.match(css,/data-tc-modal/);
  assert.match(css,/\[data-tc-wallets-modal-container="true"\]\[data-tc-modal="true"\]\s*> div\s*\{/);
  const backdrop=css.split('[data-tc-wallets-modal-container="true"][data-tc-modal="true"] {')[1].split("}")[0];
  assert.match(backdrop,/width: 100%/);
  assert.match(backdrop,/max-width: none/);
  assert.doesNotMatch(backdrop,/72dvh/);
  assert.match(css,/max-height: min\(72dvh, 38rem\)/);
  assert.doesNotMatch(css,/data-tc-actions-modal-container|data-tc-confirm-modal|!important/);
});
