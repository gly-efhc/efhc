import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root=fileURLToPath(new URL("../../../",import.meta.url));
const markers=[
  {
    "path": "frontend/src/components/admin/AdminDepositsDashboardRuntime.tsx",
    "name": "data-admin-deposits-dashboard-runtime",
    "value": "human-readable",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminPanelsAnalyticsRuntime.tsx",
    "name": "data-admin-panels-analytics",
    "value": "panel-analytics-overview",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminGlobalIdHistoryLookup.tsx",
    "name": "data-admin-search-geometry",
    "value": "global-id-compact-search",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminTonInboxHumanPanel.tsx",
    "name": "data-admin-search-geometry",
    "value": "global-id-compact-search",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminVipNftRequestsPanel.tsx",
    "name": "data-admin-search-geometry",
    "value": "global-id-compact-search",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/panels.tsx",
    "name": "data-admin-search-geometry",
    "value": "global-id-compact-search",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/shop.tsx",
    "name": "data-admin-search-geometry",
    "value": "global-id-compact-search",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/referrals.tsx",
    "name": "data-admin-search-geometry",
    "value": "global-id-compact-search",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminLogsEventsDashboardRuntime.tsx",
    "name": "data-admin-logs-list-mode",
    "value": "selected-global-id",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminTasksEditorPanel.tsx",
    "name": "data-admin-task-editor",
    "value": "minimal-task-editor",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminSystemHealthDashboardRuntime.tsx",
    "name": "data-admin-system-health-dashboard-runtime",
    "value": "simple-system-health",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminSystemHealthDashboardRuntime.tsx",
    "name": "data-admin-system-owner-correction",
    "value": "owner-layout",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminSystemHealthDashboardRuntime.tsx",
    "name": "data-owner-highlight",
    "value": "theme-highlight",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminSystemHealthDashboardRuntime.tsx",
    "name": "data-admin-system-card-layout",
    "value": "withdrawal-card-layout",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminTonInboxHumanPanel.tsx",
    "name": "data-admin-deposit-layout",
    "value": "kpi-search-logs-operations",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminTonInboxHumanPanel.tsx",
    "name": "data-admin-efhc-deposits-summary",
    "value": "direct-payments-summary",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminTonInboxHumanPanel.tsx",
    "name": "data-admin-direct-deposit-log-export",
    "value": "json-csv-txt-xlsx",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminVipNftRequestsPanel.tsx",
    "name": "data-admin-vip-audit-export",
    "value": "json-csv-txt-xlsx",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminVipNftRequestsPanel.tsx",
    "name": "data-admin-vip-audit-download",
    "value": "filtered-audit-download",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminVipNftRequestsPanel.tsx",
    "name": "data-admin-vip-request-list",
    "value": "fifo-oldest-first",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/components/admin/AdminVipNftRequestsPanel.tsx",
    "name": "data-admin-vip-terminal-audit",
    "value": "read-only-terminal-audit",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/features/admin/AdminSystemDiagnosticsPage.tsx",
    "name": "data-admin-system-simple",
    "value": "simple",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/features/admin/AdminHubPage.tsx",
    "name": "data-admin-hub-surface",
    "value": "shop-style-list-modal",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/bank.tsx",
    "name": "data-admin-bank-log-export",
    "value": "server-json-csv-xlsx",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/ads.tsx",
    "name": "data-admin-ads-surface",
    "value": "tasks-simple",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/ads.tsx",
    "name": "data-admin-ads-owner-correction",
    "value": "owner-layout",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/ads.tsx",
    "name": "data-admin-ads-map",
    "value": "provider-metrics",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/ads.tsx",
    "name": "data-admin-ads-period-metrics",
    "value": "selected-period",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/ads.tsx",
    "name": "data-admin-ads-position-layout",
    "value": "withdrawal-cards",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/ads.tsx",
    "name": "data-admin-ads-analytics",
    "value": "collapsed",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/vip-nft.tsx",
    "name": "data-admin-vip-nft-page",
    "value": "payout-modal",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/panels.tsx",
    "name": "data-admin-panels-log-export",
    "value": "json-csv-txt-xlsx",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/shop.tsx",
    "name": "data-admin-shop-vip-map-page",
    "value": "vip-number-map",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/shop.tsx",
    "name": "data-admin-shop-orders-log-export",
    "value": "json-csv-xlsx-paid-only",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/withdrawals.tsx",
    "name": "data-admin-search-geometry",
    "value": "global-id-history-search",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/reports.tsx",
    "name": "data-admin-search-geometry",
    "value": "global-id-history-search",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/withdrawals.tsx",
    "name": "data-admin-withdrawals-log-export",
    "value": "json-csv-txt-xlsx",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/withdrawals.tsx",
    "name": "data-withdraw-decision-modal",
    "value": "withdraw-decision",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/withdrawals.tsx",
    "name": "data-withdraw-primary-actions",
    "value": "primary-actions",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/reports.tsx",
    "name": "data-admin-reports-global-id-scope",
    "value": "global-id-reports",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/referrals.tsx",
    "name": "data-admin-referrals-surface",
    "value": "global-id-stats-export",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/referrals.tsx",
    "name": "data-admin-referrals-export-strip",
    "value": "equal-width",
    "occurrences": 1,
    "dynamic": false
  },
  {
    "path": "frontend/src/pages/admin/referrals.tsx",
    "name": "data-admin-referrals-single-user-export",
    "value": "server-scoped-owner-proof-",
    "occurrences": 1,
    "dynamic": true
  }
];
const escape=value=>value.replace(/[.*+?^${}()|[\]\\]/g,"\\$&");
const read=path=>readFileSync(resolve(root,path),"utf8");

function cssFiles(path){
  return readdirSync(resolve(root,path),{withFileTypes:true}).flatMap(entry=>{
    const child=path+"/"+entry.name;
    return entry.isDirectory()?cssFiles(child):entry.isFile()&&entry.name.endsWith(".css")?[child]:[];
  });
}

function hasValue(operator,actual,expected,insensitive){
  if(!operator)return true;
  if(insensitive){actual=actual.toLowerCase();expected=expected.toLowerCase();}
  switch(operator){
    case "=":return actual===expected;
    case "^=":return actual.startsWith(expected);
    case "$=":return actual.endsWith(expected);
    case "*=":return actual.includes(expected);
    case "~=":return actual.split(/\s+/).includes(expected);
    case "|=":return actual===expected||actual.startsWith(expected+"-");
    default:throw new Error("Unknown CSS attribute operator: "+operator);
  }
}

test("all chosen Admin-only markers use neutral value identities, without structural changes",()=>{
  assert.equal(markers.reduce((sum,marker)=>sum+marker.occurrences,0),43);
  assert.equal(new Set(markers.map(marker=>marker.name+"="+marker.value)).size,37);
  for(const marker of markers){
    const source=read(marker.path);
    if(marker.dynamic){
      assert.equal(source.split(marker.name+'={`'+marker.value+'${').length-1,marker.occurrences);
    }else{
      const exact=new RegExp("\\b"+escape(marker.name)+"\\s*=\\s*[\"']"+escape(marker.value)+"[\"']","g");
      assert.equal(source.match(exact)?.length??0,marker.occurrences,marker.path+" "+marker.name);
    }
  }
});

test("new data marker values activate no different historical or current CSS selector",()=>{
  const files=[...cssFiles("frontend/src"),...cssFiles("frontend/public")];
  const css=files.map(read).join("\n");
  let checked=0;
  const pairs=new Map(markers.map(marker=>[marker.name+"="+marker.value,marker]));
  for(const marker of pairs.values()){
    const reg=new RegExp("\\["+escape(marker.name)+"(?=\\s|\\]|[~|^$*=])\\s*(?:([~|^$]?=)\\s*(?:[\"']([^\"']*)[\"']|([^\\]\\s]+))\\s*([iIsS])?)?\\s*\\]","g");
    for(const selector of css.matchAll(reg)){
      const expected=selector[2]??selector[3]??"";
      const insensitive=/i/i.test(selector[4]??"");
      const value=marker.value+(marker.dynamic?"json":"");
      assert.equal(hasValue(selector[1],value,expected,insensitive),
        hasValue(selector[1],"efhc-neutral-marker-probe",expected,insensitive),selector[0]);
      checked++;
    }
  }
  assert.ok(checked>0,"CSS selector audit must exercise actual consumers");
});
