import { fileURLToPath as sourcePathFromUrl } from 'node:url';
const sourceUrl = new URL('../../../frontend/src/reconstruction/', import.meta.url);
const sourceDir = sourcePathFromUrl(new URL('.', sourceUrl));
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import crypto from 'node:crypto';
const read=(path)=>fs.readFileSync(new URL(path,sourceUrl),'utf8');
const blobHash=(path)=>{ const bytes=fs.readFileSync(new URL(path,sourceUrl)); return crypto.createHash('sha1').update(`blob ${bytes.length}\0`).update(bytes).digest('hex'); };
test('App restores approved layout CSS entry and fixes TS compilation variables',()=>{
const src=read('../pages/_app.tsx');
assert.match(src,/const router = useRouter\(\);/);
assert.match(src,/const isBrowserShop = router\.pathname/);
assert.match(src,/import \"\.\.\/styles\/globals\.css\";/);
assert.doesNotMatch(src,/import \"\.\.\/styles\/user-shell-layout\.css\";/);
assert.doesNotMatch(src,/import \"\.\.\/styles\/bottom-navigation-dots\.css\";/);
});
test('Frozen historical references and stable palette data retain byte identity',()=>{
// Mutable React/CSS are intentionally changed by OWNER-authorized UI tasks.
// Their rendered and source contracts are checked separately; only the frozen
// reference artifacts and stable palette data belong in this hash guard.
const values={"public/FRONTEND_v866.css":"3f4c5dbb725c1e763ae7397e875954b22e5ccf66","public/SHOP_v866.css":"df56d089b698ef858d195d0a9064aa887bf6dd9f","src/design-system/color-theme-registry.json":"77e09550ba29c4148b07383396da85338c3dab89"};
for(const [p,sha] of Object.entries(values))assert.equal(blobHash('../../'+p),sha,`${p} modified`);
});
