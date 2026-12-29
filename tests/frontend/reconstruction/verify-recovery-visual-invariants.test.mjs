const sourceUrl = new URL('../../../frontend/src/reconstruction/', import.meta.url);
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import crypto from 'node:crypto';
const blobHash=(path)=>{ const bytes=fs.readFileSync(new URL(path,sourceUrl)); return crypto.createHash('sha1').update(`blob ${bytes.length}\0`).update(bytes).digest('hex'); };
test('OWNER-approved color palette data retain byte identity',()=>{
// The current palette remains a protected identity. Delivered runtime CSS is
// intentionally mutable during OWNER-approved design polish and is checked by
// current React source/behavior and rendered tests, not old extraction hashes.
const values={"src/design-system/color-theme-registry.json":"77e09550ba29c4148b07383396da85338c3dab89"};
for(const [p,sha] of Object.entries(values))assert.equal(blobHash('../../'+p),sha,`${p} modified`);
});
