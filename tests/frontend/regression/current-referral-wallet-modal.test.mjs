import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync, readdirSync } from "node:fs";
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
test("official TonConnect owns wallet UI geometry without EFHC CSS overrides",()=>{
  assert.doesNotMatch(read("src/pages/_app.tsx"), /tonconnect-modal\.css/);
  assert.equal(existsSync(new URL("../../../frontend/src/styles/tonconnect-modal.css", import.meta.url)), false);
  const visit = (dir) => {
    for (const entry of readdirSync(dir,{withFileTypes:true})) {
      const child = new URL(entry.name + (entry.isDirectory()?"/":""),dir);
      if(entry.isDirectory()) visit(child);
      else if (/\.css$/.test(entry.name)) {
        const source=readFileSync(child,"utf8").replace(/\/\*[\s\S]*?\*\//g,"");
        assert.doesNotMatch(source, /(?:#tc-widget-root|#efhc-wallet-overlay-root|\[\s*data-tc-[\w-]+|\btc-root\b)/i, child.pathname);
      }
    }
  };
  visit(new URL("../../../frontend/src/styles/", import.meta.url));
  visit(new URL("../../../frontend/public/", import.meta.url));
  assert.match(read("src/lib/wallet-provider/WalletProvider.tsx"),/import\("@tonconnect\/ui-react"\)/);
  assert.match(read("src/lib/wallet-provider/adapters/TonConnectAdapter.ts"),/await ui\.openModal\(\)/);
});

test("official wallet root is configured only by the public provider API",()=>{
  const provider=read("src/lib/wallet-provider/WalletProvider.tsx");
  const document=read("src/pages/_document.tsx");
  const modal=read("src/components/ui/Modal.tsx");
  assert.match(provider,/widgetRootId=\{OFFICIAL_WALLET_ROOT_ID\}/);
  assert.match(document,/<div id=\{OFFICIAL_WALLET_ROOT_ID\} \/>/);
  assert.doesNotMatch(modal,/data-tc-|tc-widget-root/);
  assert.doesNotMatch(read("src/styles/globals.css"),/html\[data-reduce-motion="1"\]\s+\*/);
});
