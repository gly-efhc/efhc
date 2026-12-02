// CI-only: authenticate real TEST sessions without adding new storage identities.
import assert from 'node:assert/strict';
import fs from 'node:fs';
function sourceKey(file,name){
 const content=fs.readFileSync(new URL(file,import.meta.url),'utf8');
 const matches=[...content.matchAll(new RegExp('^const '+name+' = "([^"]+)";$','gm'))];
 assert.equal(matches.length,1,'Existing session storage contract must resolve exactly once');
 return matches[0][1];
}
const authKey=sourceKey('../../../frontend/src/lib/auth-session.ts','STORAGE_KEY');
const scopeKey=sourceKey('../../../frontend/src/demo/session.ts','DEMO_SCOPE_KEY');
const ownerId='0000000088';
export async function authenticatedContext(context,base,role){
 const configured=process.env.NEXT_PUBLIC_EFHC_BACKEND_API_ORIGIN||process.env.NEXT_PUBLIC_EFHC_DEMO_API_ORIGIN;
 let target;
 try{target=new URL(configured)}catch{throw new Error('TEST API origin missing or invalid')}
 assert.ok(target.protocol==='https:'&&target.hostname.endsWith('.onrender.com')&&!target.username&&!target.password&&target.pathname==='/'&&!target.search&&!target.hash,'TEST API must be an exact Render HTTPS origin');
 const origin=target.origin;
 const read=kind=>{
  let value;
  try{value=JSON.parse(process.env['EFHC_PARITY_'+kind+'_SESSION']||'null')}catch{throw new Error('TEST '+kind+' session configuration invalid')}
  if(!value||!/^[0-9]{10}$/.test(value.global_id)||['0000000000',ownerId].includes(value.global_id)||!/^[A-Za-z0-9_-]{32,128}$/.test(value.access_token)||!Number.isFinite(Date.parse(value.expires_at))||Date.parse(value.expires_at)<=Date.now()||!['guest','operator','native'].includes(value.scope)||value.api_origin!==origin)
   throw new Error('TEST '+kind+' requires an unexpired dedicated session for the approved API audience');
  return value;
 };
 const user=read('USER'),admin=read('ADMIN');
 assert.ok(user.global_id!==admin.global_id&&user.access_token!==admin.access_token,'TEST USER and ADMIN must be separate');
 const account=role==='admin'?admin:user;
 const headers={Authorization:'Bearer '+account.access_token};
 const request=path=>fetch(origin+path,{headers,redirect:'error',signal:AbortSignal.timeout(15000)});
 const session=await request('/api/auth/session');
 assert.ok(session.ok,'TEST session preflight failed: HTTP '+session.status);
 assert.ok((await session.json()).global_id===account.global_id,'TEST session identity mismatch');
 const access=await request('/api/admin/access');
 if(role==='admin'){
  assert.ok(access.ok,'TEST ADMIN authorization failed: HTTP '+access.status);
  const data=await access.json();
  assert.ok(data.global_id===account.global_id&&typeof data.role==='string'&&data.role.trim(),'TEST ADMIN identity not attested');
 }else assert.ok([401,403].includes(access.status),'TEST USER must be denied Admin');
 await context.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url());
  return url.origin===new URL(base).origin||(url.origin===origin&&url.pathname.startsWith('/api/')&&['GET','HEAD','OPTIONS'].includes(req.method()))?route.continue():route.abort();
 });
 await context.addInitScript(({localOrigin,credential,scope,authKey,scopeKey})=>{
  if(location.origin!==localOrigin)return;
  sessionStorage.setItem(authKey,JSON.stringify(credential));
  if(scope!=='native')sessionStorage.setItem(scopeKey,scope);
 },{localOrigin:new URL(base).origin,credential:{access_token:account.access_token,token_type:'Bearer',expires_at:account.expires_at},scope:account.scope,authKey,scopeKey});
}
