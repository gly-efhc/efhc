// CI-only: authenticate real TEST sessions without adding new storage identities.
import assert from 'node:assert/strict';
import fs from 'node:fs';
function sourceKey(file,name){
 const content=fs.readFileSync(new URL(file,import.meta.url),'utf8');
 const matches=[...content.matchAll(new RegExp('^(?:export )?const '+name+' = "([^"]+)";$','gm'))];
 assert.equal(matches.length,1,'Existing session storage contract must resolve exactly once');
 return matches[0][1];
}
const authKey=sourceKey('../../../frontend/src/lib/auth-session.ts','STORAGE_KEY');
const scopeKey=sourceKey('../../../frontend/src/demo/session.ts','DEMO_SCOPE_KEY');
const ownerId='0000000088';
const credentialPattern=/^[A-Za-z0-9_-]{32,128}$/;
const resumePattern=/^[A-Za-z0-9_-]{32,256}$/;
const sessionCache=new Map();
function config(kind,origin){
 let value;
 try{value=JSON.parse(process.env['EFHC_PARITY_'+kind+'_SESSION']||'null')}catch{throw new Error('TEST '+kind+' session configuration invalid')}
 if(!value||!/^000000[3][0-9]{3}$|^0000004000$/.test(value.global_id)||Number(value.global_id)<3001||value.global_id===ownerId||value.api_origin!==origin||!['guest','operator','native'].includes(value.scope))
  throw new Error('TEST '+kind+' requires a dedicated identity for the approved API audience');
 if(value.resume_token!==undefined&&!resumePattern.test(value.resume_token))throw new Error('TEST '+kind+' resume credential invalid');
 return value;
}
function targetOrigin(){
 const configured=process.env.NEXT_PUBLIC_EFHC_BACKEND_API_ORIGIN||process.env.NEXT_PUBLIC_EFHC_DEMO_API_ORIGIN;
 let target;try{target=new URL(configured)}catch{throw new Error('TEST API origin missing or invalid')}
 assert.ok(target.protocol==='https:'&&target.hostname.endsWith('.onrender.com')&&!target.username&&!target.password&&target.pathname==='/'&&!target.search&&!target.hash,'TEST API must be an exact Render HTTPS origin');
 return target.origin;
}
const usable=value=>credentialPattern.test(value.access_token||'')&&Number.isFinite(Date.parse(value.expires_at))&&Date.parse(value.expires_at)>Date.now()+30000;
const request=(origin,path,options={})=>fetch(origin+path,{...options,redirect:'error',signal:AbortSignal.timeout(15000),cache:'no-store'});
async function verifySession(origin,account){
 if(!usable(account))return false;
 const result=await request(origin,'/api/auth/session',{headers:{Authorization:'Bearer '+account.access_token}});
 if(result.status===401||result.status===403)return false;
 assert.ok(result.ok,'TEST session preflight failed: HTTP '+result.status);
 assert.equal((await result.json()).global_id,account.global_id,'TEST session identity mismatch');
 return true;
}
async function resume(origin,account,kind){
 if(!resumePattern.test(account.resume_token||'')||account.scope==='native')throw new Error('TEST '+kind+' requires a dedicated resume credential');
 // Older TEST deployments ignore unknown request fields and can allocate a new slot.
 // Never send a resume request until the exact strict server contract is advertised.
 const schema=await request(origin,'/openapi.json');
 assert.ok(schema.ok,'Strict TEST resume contract unavailable');
 const doc=await schema.json();
 const operation=doc.paths?.['/api/staging/guest']?.post;
 const ref=operation?.requestBody?.content?.['application/json']?.schema;
 const schemas=doc.components?.schemas||{};
 const found=[ref,...(ref?.anyOf||[])].some(s=>{
  const resolved=s?.$ref?.startsWith('#/components/schemas/')?schemas[s.$ref.split('/').at(-1)]:s;
  return !!resolved?.properties?.expected_global_id;
 });
 assert.ok(found,'Strict TEST resume contract is not deployed');
 const response=await request(origin,'/api/staging/guest',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({resume_token:account.resume_token,expected_global_id:account.global_id})});
 assert.ok(response.ok,'TEST '+kind+' resume denied: HTTP '+response.status);
 const value=await response.json();
 assert.ok(value.global_id===account.global_id&&value.scope==='guest'&&value.guest_resume_token===account.resume_token&&credentialPattern.test(value.demo_bearer_token||'')&&Number.isFinite(value.expires_at_epoch),'TEST resume identity or credential mismatch');
 const fresh={...account,scope:'guest',access_token:value.demo_bearer_token,expires_at:new Date(value.expires_at_epoch*1000).toISOString()};
 assert.ok(await verifySession(origin,fresh),'Resumed TEST session not attested');
 return fresh;
}
async function resolveAccount(origin,kind,configured){
 const key=origin+'/'+kind;
 const account=sessionCache.get(key)||configured;
 const fresh=await verifySession(origin,account)?account:await resume(origin,account,kind);
 const access=await request(origin,'/api/admin/access',{headers:{Authorization:'Bearer '+fresh.access_token}});
 if(kind==='ADMIN'){
  assert.ok(access.ok,'TEST ADMIN authorization failed: HTTP '+access.status);
  const data=await access.json();
  assert.ok(data.global_id===fresh.global_id&&data.role==='SuperAdmin','TEST ADMIN identity not attested');
 }else assert.ok([401,403].includes(access.status),'TEST USER must be denied Admin');
 sessionCache.set(key,fresh);
 return fresh;
}
const preflightCache=new Map();
function initialPreflight(kind,origin,configured){
 const key=origin+'/'+kind;
 if(!preflightCache.has(key))preflightCache.set(key,resolveAccount(origin,kind,configured).then(()=>({ok:true}),error=>({ok:false,error})));
 return preflightCache.get(key);
}
export async function preflightTestSessions(){
 const origin=targetOrigin(),user=config('USER',origin),admin=config('ADMIN',origin);
 assert.notEqual(user.global_id,admin.global_id,'TEST USER and ADMIN must be separate');
 if(user.access_token&&admin.access_token)assert.notEqual(user.access_token,admin.access_token,'TEST bearer credentials must be separate');
 if(user.resume_token&&admin.resume_token)assert.notEqual(user.resume_token,admin.resume_token,'TEST resume credentials must be separate');
 const results=await Promise.all([initialPreflight('USER',origin,user),initialPreflight('ADMIN',origin,admin)]);
 return Object.fromEntries(['USER','ADMIN'].map((kind,i)=>[kind,results[i].ok?'PASS':'FAIL']));
}
export async function authenticatedContext(context,base,role){
 const origin=targetOrigin(),user=config('USER',origin),admin=config('ADMIN',origin);
 assert.notEqual(user.global_id,admin.global_id,'TEST USER and ADMIN must be separate');
 if(user.access_token&&admin.access_token)assert.notEqual(user.access_token,admin.access_token,'TEST bearer credentials must be separate');
 if(user.resume_token&&admin.resume_token)assert.notEqual(user.resume_token,admin.resume_token,'TEST resume credentials must be separate');
 const kind=role==='admin'?'ADMIN':'USER',configured=role==='admin'?admin:user;
 const initial=await initialPreflight(kind,origin,configured);
 if(!initial.ok)throw initial.error;
 const account=await resolveAccount(origin,kind,configured);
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
