/** Public Pages with original EFHC UI and real Neon TEST-backed sessions.
 * This is a smoke test: no writes, no credentials in logs or screenshots.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';

const require = createRequire(process.env.EFHC_BROWSER_TOOLS || new URL('../../../frontend/package.json',import.meta.url));
const {chromium} = require('playwright-core');
const base = (process.env.EFHC_PAGES_URL || 'https://gly-efhc.github.io/efhc/').replace(/\/?$/, '/');
const artifacts = process.env.EFHC_PARITY_ARTIFACTS || '/tmp/efhc-live-pages';
await fs.mkdir(artifacts,{recursive:true});

const pagesDir=path.resolve('frontend/src/pages');
const entries=await fs.readdir(pagesDir,{recursive:true});
const routes=entries.filter(item=>{
  if(!item.endsWith('.tsx')||item.startsWith('api/'))return false;
  if(item.split('/').some(seg=>seg.startsWith('_')||seg.startsWith('[')))return false;
  if(['404.tsx','500.tsx'].includes(item))return false;
  return true;
}).map(item=>item.replace(/\.tsx$/,'').replace(/(^|\/)index$/,'').replace(/^\//,'')).sort();
const errors=[];
const routeChecks=[];
let browser;
let page;
try {
  for(const route of routes) {
    const url = base + (route ? route+'/' : '');
    const response = await fetch(url,{redirect:'follow',signal:AbortSignal.timeout(18000)});
    routeChecks.push({route:route||'/',status:response.status});
    assert.equal(response.status,200,'Static Pages route unavailable: '+url);
  }
  console.log('LIVE_STATIC_ROUTES_PASS count='+routeChecks.length);
  browser=await chromium.launch({
    executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome',
    headless:true,
    args:['--no-sandbox','--disable-dev-shm-usage'],
  });
  const context=await browser.newContext({viewport:{width:390,height:844}});
  page=await context.newPage();
  page.on('pageerror',error=>errors.push(error.message));
  page.setDefaultTimeout(40000);
  async function visit(route,locator){
    await page.goto(base+route,{waitUntil:'domcontentloaded',timeout:45000});
    await page.locator(locator).waitFor({state:'visible',timeout:60000});
    assert.ok(!/Application error|ZodError/.test(await page.locator('body').innerText()),'React application error on '+route);
    console.log('LIVE_BROWSER_ROUTE_PASS '+route);
  }
  await visit('web-profile/','[data-profile-global-id]');
  await page.waitForFunction(() => {
    const gid=document.querySelector('[data-profile-global-id]')?.getAttribute('data-profile-global-id')||'';
    return /^[0-9]{10}$/.test(gid) && Number(gid)>=3001 && Number(gid)<=4000;
  },null,{timeout:60000});
  console.log('GENESIS_REAL_USER_PROFILE_ID_PASS');
  await visit('panels/','#efhc-main-content');
  const taskReads=['/api/tasks/catalog','/api/tasks/my','/api/tasks/earnings/me'].map(path=>
    page.waitForResponse(response=>new URL(response.url()).pathname===path&&response.status()===200));
  await visit('tasks/','[data-public-surface="tasks"]');
  await Promise.all(taskReads);
  // HTTP 200 does not mean the account-scoped query and React render have settled.
  // Require a real card, but wait on the UI itself instead of a fixed delay.
  const taskGrid=page.locator('[data-public-surface="tasks"] .efhc-tasks-grid');
  await taskGrid.locator('[data-task-card]').first().waitFor({state:'visible',timeout:15000});
  assert.equal(await taskGrid.count(),1,'Tasks must remain after its real data arrives');
  assert.equal(await page.locator('[data-tasks-window="shared"] .efhc-tasks-grid [data-task-card]').count(),
    await taskGrid.locator('[data-task-card]').count(),'Summary and cards must share their page frame');
  assert.equal(await taskGrid.evaluate(node=>getComputedStyle(node).overflowY),'visible',
    'Tasks cards must scroll in the page, not under a separate scroll frame');
  assert.equal(await page.locator('[data-app-render-error]').count(),0,'handled React failure is not a working page');
  console.log('LIVE_REAL_TASKS_RENDER_AFTER_DATA_PASS');
  await page.addInitScript(() => {
    Object.defineProperty(navigator,"clipboard",{configurable:true,value:{
      async writeText(text){window.__efhcCopiedReferral=text;}
    }});
  });
  await visit('referrals/','input[data-referral-link-presentation="full-scroll"]');
  const referralField=page.locator('input[data-referral-link-presentation="full-scroll"]');
  const referralValue=await referralField.inputValue();
  assert.ok(new URL(referralValue).searchParams.get('start')?.startsWith('ref_'),'read-only referral input must contain full deep link');
  assert.equal(await referralField.getAttribute('readonly'),'');
  await page.locator('[data-referral-action="copy-link"]').click();
  assert.equal(await page.evaluate(()=>window.__efhcCopiedReferral),referralValue,'copy must preserve the full input value');
  console.log('LIVE_REFERRAL_FULL_INPUT_COPY_PASS');
  // A public guest has no Admin privileges. The protected UI may deny the
  // route by redirecting or by rendering a denial screen; both must exclude
  // privileged summaries and controls.
  for(const route of ['admin/','admin/users/','admin/bank/','admin/panels/','admin/reports/']) {
    await page.goto(base+route,{waitUntil:'domcontentloaded',timeout:45000});
    await page.waitForTimeout(1500);
    assert.equal(await page.getByText('Административные модули',{exact:true}).count(),0,
      'Unprivileged guest can view Admin module links: '+route);
    assert.equal(await page.locator('[data-admin-business-summary],[data-admin-user-profile="profile-composition"],[data-admin-home-bank-charts="reserve-left-circulation-right"]').count(),0,
      'Unprivileged guest can view Admin financial or user data: '+route);
    const hasDenial = await page.getByText('Доступ запрещён.',{exact:true}).count()>0;
    const hasAdminSurface = await page.locator('[data-admin-route]').count()>0;
    assert.ok(hasDenial || !hasAdminSurface,
      'An unprivileged guest was shown Admin chrome without a denial: '+route);
    console.log('GENESIS_GUEST_ADMIN_UI_DENIED_PASS '+route);
  }
  console.log('GENESIS_PROTECTED_ADMIN_ROUTES_DENIED_PASS');
  if(errors.length)throw new Error('Unhandled client exceptions: '+JSON.stringify(errors.slice(0,4)));
  console.log('GENESIS_LIVE_BROWSER_GUEST_PASS');
} catch(error) {
  console.error('GENESIS_LIVE_BROWSER_GUEST_FAILED '+String(error.message||error));
  if(page) {
    await page.screenshot({path:path.join(artifacts,'live-pages-failure.png'),fullPage:true}).catch(()=>{});
  }
  process.exitCode=1;
} finally {
  await fs.writeFile(path.join(artifacts,'routes.json'),JSON.stringify({base,routeChecks,errorCount:errors.length,errors:errors.slice(0,12)},null,2));
  if(browser)await browser.close();
}
