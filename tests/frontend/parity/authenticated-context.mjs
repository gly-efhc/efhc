// CI-only: use server-issued, short-lived TEST sessions, never an identity as a credential.
// Do not log credentials or collect authenticated DOM/screenshots as public CI artifacts.
import assert from 'node:assert/strict';
const origin = 'https://efhc-cycle0032-demo-api.onrender.com';
const ownerId = '0000000088';
export async function authenticatedContext(context, base, role) {
 const configured = process.env.NEXT_PUBLIC_EFHC_BACKEND_API_ORIGIN || process.env.NEXT_PUBLIC_EFHC_DEMO_API_ORIGIN;
 assert.equal(configured?.replace(/\/$/,''),origin,'TEST API origin must match the approved Render service');
 const read = kind => {
  let value;
  try { value=JSON.parse(process.env['EFHC_PARITY_'+kind+'_SESSION'] || 'null'); } catch { throw new Error('TEST '+kind+' session configuration invalid'); }
  if (!value || !/^[0-9]{10}$/.test(value.global_id) || ['0000000000',ownerId].includes(value.global_id) ||
      !/^[A-Za-z0-9_-]{32,128}$/.test(value.access_token) || !Number.isFinite(Date.parse(value.expires_at)) ||
      Date.parse(value.expires_at)<=Date.now() || !['guest','operator', 'native'].includes(value.scope))
   throw new Error('TEST '+kind+' requires an unexpired server-issued dedicated session');
  return value;
 };
 const user=read('USER'),admin=read('ADMIN');
 assert.ok(user.global_id!==admin.global_id && user.access_token!==admin.access_token,'TEST USER and ADMIN must be separate');
 const account=role==='admin'?admin:user;
 const headers={Authorization:'Bearer '+account.access_token};
 const request=async (path,identity)=>fetch(origin+path,{headers:identity,redirect:'error',signal:AbortSignal.timeout(15000)});
 // Check the actual backend session and role. No mocked data or inferred permissions.
 const session=await request('/api/auth/session',headers);
 assert.ok(session.ok,'TEST session preflight failed: HTTP '+session.status);
 const sessionData=await session.json();
 assert.ok(sessionData.global_id===account.global_id,'TEST session identity mismatch');
 const access=await request('/api/admin/access',headers);
 if(role==='admin'){
  assert.ok(access.ok,'TEST ADMIN authorization failed: HTTP '+access.status);
  const data=await access.json();
  assert.ok(data.global_id===account.global_id && typeof data.role==='string' && data.role.trim(),'TEST ADMIN identity not attested');
 }else assert.ok([401,403].includes(access.status),'TEST USER must be denied Admin');
 // Keep the authenticated context read-only. Navigation and rendering are local;
 // only the exact TEST API may receive read requests.
 await context.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url());
  return url.origin===new URL(base).origin ||
   (url.origin===origin && url.pathname.startsWith('/api/') && ['GET','HEAD','OPTIONS'].includes(req.method()))
   ?route.continue():route.abort();
 });
 await context.addInitScript(({localOrigin,credential,scope})=>{
  if(location.origin!==localOrigin)return;
  sessionStorage.setItem('efhc.auth.session.v1',JSON.stringify(credential));
  if(scope!=='native')sessionStorage.setItem('efhc.demo.session.scope.v1',scope);
 },{localOrigin:new URL(base).origin,credential:{access_token:account.access_token,token_type:'Bearer',expires_at:account.expires_at},scope:account.scope});
}
