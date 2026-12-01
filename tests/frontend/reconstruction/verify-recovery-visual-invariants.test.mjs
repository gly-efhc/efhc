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
test('App preserves approved visual baseline globals/HUB/Layout and frozen stylesheet SHA',()=>{
// Compare against the independently verified current main blobs, not historical visual acceptance.
const values={"src/styles/globals.css":"487bb2f3ac143de1a97b92202fca5ec93ea0a169","src/features/hub/HubPage.tsx":"6414894e12697fe7573c90783e2520fd544582c5","src/components/Layout.tsx":"ae15b2f4f7ea9bc5b02a5a0820a2b83133170a46","public/FRONTEND_v866.css":"3f4c5dbb725c1e763ae7397e875954b22e5ccf66","public/SHOP_v866.css":"df56d089b698ef858d195d0a9064aa887bf6dd9f","src/design-system/color-theme-registry.json":"77e09550ba29c4148b07383396da85338c3dab89"};
for(const [p,sha] of Object.entries(values))assert.equal(blobHash('../../'+p),sha,`${p} modified`);
});
