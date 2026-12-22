import assert from 'node:assert/strict';
import fs from 'node:fs';
// Resolve storage identities from their owning source instead of duplicating old names.
export function sourceStorageKey(relativePath,declaration){
 const text=fs.readFileSync(new URL(relativePath,import.meta.url),'utf8');
 const matches=[...text.matchAll(new RegExp('^const '+declaration+' = "([^"]+)";$','gm'))];
 assert.equal(matches.length,1,'canonical storage declaration must resolve exactly once');
 return matches[0][1];
}
export const settingsStorageKey=sourceStorageKey('../../../frontend/src/lib/settings.ts','KEY');
export const userCacheStorageKey=sourceStorageKey('../../../frontend/src/lib/userDataCache.ts','KEY');
